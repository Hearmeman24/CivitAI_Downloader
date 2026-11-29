"""Offline tests for the LoRA Manager web UI backend."""

from __future__ import annotations

import http.client
import io
import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import lora_manager as lm


def safetensors_bytes(keys=("lora_unet_down.lora_up.weight",), extra=b"") -> bytes:
    header = {"__metadata__": {"format": "pt"}}
    offset = 0
    for key in keys:
        header[key] = {
            "dtype": "F16",
            "shape": [2],
            "data_offsets": [offset, offset + 4],
        }
        offset += 4
    raw = json.dumps(header).encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw + b"\0" * offset + extra


def trainer_lora(metadata) -> bytes:
    header = {
        "__metadata__": metadata,
        "lora_unet_x.lora_up.weight": {
            "dtype": "F16",
            "shape": [2],
            "data_offsets": [0, 4],
        },
    }
    raw = json.dumps(header).encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw + b"\0" * 4


class FakeResponse:
    def __init__(self, body: bytes, status=200, headers=None):
        self.body = body
        self.status_code = status
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, chunk_size=1):
        for index in range(0, len(self.body), chunk_size):
            yield self.body[index : index + chunk_size]

    def close(self):
        self.closed = True


def model_payload(versions, model_type="LORA"):
    return {
        "id": 10,
        "name": "Test LoRA",
        "type": model_type,
        "creator": {"username": "maker"},
        "stats": {"downloadCount": 1234},
        "modelVersions": versions,
    }


def version_payload(version_id, files, images=None):
    return {
        "id": version_id,
        "modelId": 10,
        "name": f"v{version_id}",
        "baseModel": "Wan Video 2.2",
        "files": [
            {
                "id": file_id,
                "name": f"file{file_id}.safetensors",
                "type": "Model",
                "sizeKB": 1024,
                "hashes": {"SHA256": f"{file_id:064X}"},
                "metadata": {"format": "SafeTensor", "fp": "fp16"},
            }
            for file_id in files
        ]
        + [{"id": 999, "name": "data.zip", "type": "Training Data", "sizeKB": 1}],
        "images": images or [],
    }


class HelperTests(unittest.TestCase):
    def test_safetensors_validation_accepts_well_formed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.safetensors"
            path.write_bytes(safetensors_bytes())
            header = lm.validate_safetensors_file(path)
            self.assertTrue(lm.looks_like_lora(header))

    def test_safetensors_validation_rejects_truncated_and_garbage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.safetensors"
            path.write_bytes(safetensors_bytes()[:-2])
            with self.assertRaises(lm.UserError):
                lm.validate_safetensors_file(path)
            path.write_bytes(b"<html>login required</html>")
            with self.assertRaises(lm.UserError):
                lm.validate_safetensors_file(path)

    def test_non_lora_weights_are_detected(self):
        header = {"bert.embeddings.weight": {}, "__metadata__": {}}
        self.assertFalse(lm.looks_like_lora(header))
        self.assertTrue(lm.looks_like_lora({"diffusion_model.x.lora_A.weight": {}}))

    def test_preview_keeps_name_and_requests_a_small_still(self):
        self.assertEqual(
            lm.preview_url("https://image.civitai.com/k/u/original=true/1.mp4"),
            "https://image.civitai.com/k/u/anim=false,width=450/1.mp4",
        )
        self.assertEqual(
            lm.preview_url("https://image.civitai.com/k/u/1.jpeg"),
            "https://image.civitai.com/k/u/anim=false,width=450/1.jpeg",
        )
        self.assertIsNone(lm.preview_url("https://evil.example/k/u/x/1.jpeg"))
        self.assertIsNone(lm.preview_url("http://image.civitai.com/k/u/x/1.jpeg"))

    def test_preview_prefers_least_explicit_image(self):
        images = [
            {
                "url": "https://image.civitai.com/k/a/original=true/1.jpeg",
                "nsfwLevel": 16,
            },
            {
                "url": "https://image.civitai.com/k/b/original=true/2.jpeg",
                "nsfwLevel": 1,
            },
        ]
        self.assertIn("/b/", lm.first_preview(images))

    def test_filenames(self):
        self.assertEqual(
            lm.filename_from_disposition(
                "attachment; filename*=UTF-8''my%20lora.safetensors"
            ),
            "my lora.safetensors",
        )
        self.assertEqual(
            lm.filename_from_disposition('attachment; filename="a.safetensors"'),
            "a.safetensors",
        )
        self.assertEqual(lm.safe_filename("/x/y/z%20q.safetensors"), "z q.safetensors")
        self.assertEqual(
            lm.safe_filename("..\\..\\evil.safetensors"), "evil.safetensors"
        )
        with self.assertRaises(lm.UserError):
            lm.safe_filename("model.ckpt")
        with self.assertRaises(lm.UserError):
            lm.safe_filename("")

    def test_hugging_face_blob_links_become_resolve_links(self):
        self.assertEqual(
            lm.normalize_direct_url(
                "https://huggingface.co/o/r/blob/main/x.safetensors"
            ),
            "https://huggingface.co/o/r/resolve/main/x.safetensors",
        )
        other = "https://cdn.example.com/blob/x.safetensors"
        self.assertEqual(lm.normalize_direct_url(other), other)

    def test_only_public_https_targets_are_fetched(self):
        def resolver(address):
            return lambda *args, **kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
            ]

        with self.assertRaisesRegex(lm.UserError, "https"):
            lm.check_public_https("http://example.com/a.safetensors")
        with self.assertRaisesRegex(lm.UserError, "credentials"):
            lm.check_public_https("https://u:p@example.com/a.safetensors")
        for address in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.0.1"):
            with (
                mock.patch("socket.getaddrinfo", resolver(address)),
                self.assertRaisesRegex(lm.UserError, "private"),
            ):
                lm.check_public_https("https://looks-public.example/a.safetensors")
        with mock.patch("socket.getaddrinfo", resolver("93.184.216.34")):
            lm.check_public_https("https://example.com/a.safetensors")

    def test_redirects_are_checked_hop_by_hop(self):
        session = mock.Mock()
        session.get.return_value = FakeResponse(
            b"", 302, {"Location": "https://internal.example/x"}
        )

        def fake_check(url):
            if "internal" in url:
                raise lm.UserError("That link points at a private network address.")

        with (
            mock.patch.object(lm, "check_public_https", side_effect=fake_check),
            self.assertRaisesRegex(lm.UserError, "private"),
        ):
            lm.open_public(session, "https://public.example/a.safetensors")
        self.assertEqual(session.get.call_count, 1)

    def test_signed_links_never_reach_errors_or_logs(self):
        message = lm.human_error(
            RuntimeError(
                "Max retries exceeded with url: /lora/mira.safetensors"
                "?sig=SECRET1&expires=9 (https://cdn.x/a?X-Goog-Signature=SECRET2)"
            )
        )
        self.assertNotIn("SECRET", message)
        self.assertIn("/lora/mira.safetensors?…", message)
        self.assertEqual(lm.scrub("Is the pod running?"), "Is the pod running?")
        buffer = io.StringIO()
        with mock.patch("sys.stdout", buffer):
            lm.log("failed", message="https://x/y.safetensors?token=abc&sig=SECRET3")
        self.assertNotIn("SECRET3", buffer.getvalue())

    def test_human_errors(self):
        self.assertIn("token", lm.human_error(RuntimeError("HTTP 401 Unauthorized")))
        self.assertIn("403", lm.human_error(RuntimeError("returned HTTP 403")))
        self.assertNotIn(
            "supersecret",
            lm.human_error(RuntimeError("https://x/?token=supersecret failed")),
        )


class DetailsHelperTests(unittest.TestCase):
    def test_training_metadata_reads_kohya_and_modelspec_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mira.safetensors"
            path.write_bytes(
                trainer_lora(
                    {
                        "ss_network_dim": "32",
                        "ss_base_model_version": "flux1",
                        "modelspec.trigger_phrase": "m1ra woman",
                        "ss_num_epochs": "None",
                        "ss_tag_frequency": json.dumps(
                            {
                                "a": {"portrait": 3, "m1ra woman": 9},
                                "b": {"portrait": 8},
                            }
                        ),
                    }
                )
            )
            meta = lm.training_metadata(path)
            labels = {fact["label"]: fact["value"] for fact in meta["facts"]}
            self.assertEqual(labels["Rank"], "32")
            self.assertEqual(labels["Trigger phrase"], "m1ra woman")
            self.assertNotIn("Epochs", labels)  # "None" is not a value
            self.assertEqual(meta["tags"], ["portrait", "m1ra woman"])
            self.assertEqual(lm.trigger_phrase(path), "m1ra woman")
            path.write_bytes(safetensors_bytes())  # no __metadata__ facts
            self.assertEqual(lm.training_metadata(path), {})
            self.assertIsNone(lm.trigger_phrase(path))
            pt = Path(tmp) / "old.pt"
            pt.write_bytes(b"not read")
            self.assertEqual(lm.training_metadata(pt), {})

    def test_gallery_urls_sizes_and_order(self):
        images = [
            {
                "url": "https://image.civitai.com/k/a/original=true/1.mp4",
                "type": "video",
                "nsfwLevel": 8,
            },
            {
                "url": "https://image.civitai.com/k/b/original=true/2.jpeg",
                "type": "image",
                "nsfwLevel": 1,
            },
            {
                "url": "https://evil.example/k/c/x/3.jpeg",
                "type": "image",
                "nsfwLevel": 1,
            },
        ]
        media = lm.gallery(images)
        self.assertEqual(len(media), 2)
        self.assertEqual(
            media[0],
            {"type": "image", "src": "https://image.civitai.com/k/b/width=450/2.jpeg"},
        )
        self.assertEqual(
            media[1]["src"],
            "https://image.civitai.com/k/a/width=450,optimized=true/1.mp4",
        )
        self.assertEqual(
            media[1]["poster"],
            "https://image.civitai.com/k/a/anim=false,width=450/1.mp4",
        )
        self.assertEqual(len(lm.gallery(images * 10, limit=3)), 3)


class ManagerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "loras"
        self.root.mkdir()
        self.manager = lm.Manager(self.root)

    def tearDown(self):
        self.tmp.cleanup()


class ResolveCivitAITests(ManagerTestCase):
    def resolve(self, link, model, versions=None):
        versions = {str(v["id"]): v for v in (versions or model["modelVersions"])}
        with (
            mock.patch.object(
                lm.dwa.CivitAIDownloader,
                "_fetch_model",
                lambda self, model_id: model if str(model_id) == "10" else None,
            ),
            mock.patch.object(
                lm.dwa.CivitAIDownloader,
                "_fetch_version",
                lambda self, version_id: versions.get(str(version_id)),
            ),
        ):
            return self.manager.resolve(link)

    def test_model_link_with_several_versions_asks(self):
        model = model_payload([version_payload(2, [21]), version_payload(1, [11])])
        result = self.resolve("https://civitai.com/models/10", model)
        self.assertFalse(result["autoStart"])
        self.assertEqual(result["selectedVersionId"], 2)
        self.assertEqual(result["selectedFileIds"], [21])
        self.assertEqual([f["id"] for f in result["versions"][0]["files"]], [21])

    def test_pinned_version_with_one_file_starts_immediately(self):
        model = model_payload([version_payload(2, [21]), version_payload(1, [11])])
        result = self.resolve("https://civitai.com/models/10?modelVersionId=1", model)
        self.assertTrue(result["autoStart"])
        self.assertEqual(result["selectedFileIds"], [11])

    def test_download_url_and_air_pin_the_file(self):
        model = model_payload([version_payload(20, [21, 22])])
        result = self.resolve(
            "https://civitai.com/api/download/models/20?fileId=22", model
        )
        self.assertTrue(result["autoStart"])
        self.assertEqual(result["selectedFileIds"], [22])
        result = self.resolve("civitai:10@20+21", model)
        self.assertEqual(result["selectedFileIds"], [21])

    def test_version_with_several_files_asks_and_skips_downloaded(self):
        model = model_payload([version_payload(2, [21, 22])])
        self.manager.library.index["x.safetensors"] = {"sha256": f"{21:064X}"}
        result = self.resolve("https://civitai.com/models/10?modelVersionId=2", model)
        self.assertFalse(result["autoStart"])
        self.assertEqual(result["selectedFileIds"], [22])
        files = result["versions"][0]["files"]
        self.assertTrue(files[0]["downloaded"])

    def test_full_air_with_base_model_and_type_prefix(self):
        model = model_payload([version_payload(20, [21, 22])])
        for link in (
            "urn:air:krea2:lora:civitai:10@20+22",
            "  URN:AIR:KREA2:LORA:CIVITAI:10@20+22  ",
        ):
            result = self.resolve(link, model)
            self.assertTrue(result["autoStart"], link)
            self.assertEqual(result["selectedFileIds"], [22], link)
        with self.assertRaisesRegex(lm.UserError, "does not belong"):
            self.resolve("urn:air:krea2:lora:civitai:10@20+99", model)

    def test_air_whose_model_and_version_disagree_is_refused(self):
        version = version_payload(20, [21])  # owned by model 10
        model = model_payload([version])
        with self.assertRaisesRegex(lm.UserError, "belongs to model 10, not model 77"):
            self.resolve("urn:air:krea2:lora:civitai:77@20+21", model, [version])
        with self.assertRaisesRegex(lm.UserError, "belongs to model 10, not model 77"):
            self.resolve(
                "https://civitai.com/models/77?modelVersionId=20", model, [version]
            )

    def test_default_tick_prefers_primary_then_safetensors(self):
        version = version_payload(20, [21, 22, 23])
        version["files"][0]["metadata"]["format"] = "PickleTensor"
        model = model_payload([version])
        result = self.resolve("https://civitai.com/models/10?modelVersionId=20", model)
        self.assertEqual(result["selectedFileIds"], [22])
        version["files"][2]["primary"] = True
        result = self.resolve("https://civitai.com/models/10?modelVersionId=20", model)
        self.assertEqual(result["selectedFileIds"], [23])
        self.assertTrue(result["versions"][0]["files"][2]["primary"])

    def test_checkpoints_are_refused(self):
        model = model_payload([version_payload(2, [21])], model_type="Checkpoint")
        with self.assertRaisesRegex(lm.UserError, "only downloads LoRAs"):
            self.resolve("https://civitai.com/models/10", model)

    def test_bare_id_that_is_both_model_and_version_is_ambiguous(self):
        version = version_payload(10, [5])
        model = model_payload([version])
        with self.assertRaisesRegex(lm.UserError, "both a model ID and a version"):
            self.resolve("10", model, [version])

    def test_non_civitai_text_is_rejected_clearly(self):
        with self.assertRaises(lm.UserError):
            self.manager.resolve("not a link")
        with self.assertRaises(lm.UserError):
            self.manager.resolve("https://civitai.com/user/someone")


class DirectDownloadTests(ManagerTestCase):
    url = "https://cdn.example.com/lora/mira.safetensors?sig=abc"

    def run_job(self, responses, filename="mira.safetensors"):
        job = lm.Job(
            id="a" * 12,
            kind="direct",
            filename=filename,
            request={"kind": "direct", "url": self.url, "filename": filename},
        )
        calls = []

        def fake_open(session, url, headers=None):
            calls.append(headers or {})
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(lm, "open_public", fake_open):
            self.manager.run_direct(job)
        return job, calls

    def test_valid_file_is_saved_and_recorded(self):
        body = safetensors_bytes()
        job, _ = self.run_job(
            [FakeResponse(body, headers={"Content-Length": str(len(body))})]
        )
        target = self.root / "mira.safetensors"
        self.assertEqual(target.read_bytes(), body)
        self.assertIsNone(job.note)
        entry = self.manager.library.index["mira.safetensors"]
        self.assertEqual(entry["origin"], {"source": "link", "host": "cdn.example.com"})
        self.assertEqual(entry["sha256"], lm.sha256_file(target))
        self.assertEqual(list(self.root.glob(".lora-manager-*.part")), [])

    def staging(self, filename="mira.safetensors", url=None):
        key = lm.hashlib.sha256(f"{url or self.url}\0{filename}".encode()).hexdigest()[
            :16
        ]
        return (
            self.root / f".lora-manager-{key}.part",
            self.root / f".lora-manager-{key}.validator",
        )

    def test_interrupted_download_resumes_with_if_range(self):
        body = safetensors_bytes()
        part, validator = self.staging()
        part.write_bytes(body[:10])
        validator.write_text('"etag-1"')
        _, calls = self.run_job(
            [
                FakeResponse(
                    body[10:],
                    206,
                    {"Content-Range": f"bytes 10-{len(body) - 1}/{len(body)}"},
                )
            ]
        )
        self.assertEqual(calls[0], {"Range": "bytes=10-", "If-Range": '"etag-1"'})
        self.assertEqual((self.root / "mira.safetensors").read_bytes(), body)
        self.assertFalse(validator.exists())

    def test_changed_file_restarts_instead_of_splicing(self):
        body = safetensors_bytes()
        part, validator = self.staging()
        part.write_bytes(b"OLD-FILE-BYTES")
        validator.write_text('"etag-old"')
        # If-Range mismatch: the server sends the whole new file with 200.
        _, calls = self.run_job([FakeResponse(body, 200, {"ETag": '"etag-new"'})])
        self.assertIn("If-Range", calls[0])
        self.assertEqual((self.root / "mira.safetensors").read_bytes(), body)

    def test_partial_without_validator_is_not_resumed(self):
        body = safetensors_bytes()
        part, _ = self.staging()
        part.write_bytes(b"UNKNOWN")
        _, calls = self.run_job([FakeResponse(body)])
        self.assertEqual(calls[0], {})
        self.assertEqual((self.root / "mira.safetensors").read_bytes(), body)

    def test_links_differing_only_by_query_do_not_share_a_partial(self):
        self.assertNotEqual(
            self.staging(url="https://cdn.example.com/dl?id=1")[0],
            self.staging(url="https://cdn.example.com/dl?id=2")[0],
        )

    def test_range_not_satisfiable_discards_partial_and_restarts(self):
        body = safetensors_bytes()
        part, validator = self.staging()
        part.write_bytes(b"x" * (len(body) + 50))
        validator.write_text('"etag-1"')
        _, calls = self.run_job(
            [lm.UserError("The server answered HTTP 416."), FakeResponse(body)]
        )
        self.assertEqual(calls[1], {})
        self.assertEqual((self.root / "mira.safetensors").read_bytes(), body)

    def test_oversized_result_is_discarded(self):
        body = safetensors_bytes()
        with self.assertRaisesRegex(lm.UserError, "larger than expected"):
            self.run_job(
                [
                    FakeResponse(
                        body + b"extra", headers={"Content-Length": str(len(body))}
                    )
                ]
            )
        self.assertEqual(list(self.root.glob(".lora-manager-*")), [])

    def test_short_transfer_fails_and_keeps_partial_for_retry(self):
        body = safetensors_bytes()
        with self.assertRaisesRegex(lm.UserError, "stopped early"):
            self.run_job(
                [FakeResponse(body[:20], headers={"Content-Length": str(len(body))})]
            )
        self.assertFalse((self.root / "mira.safetensors").exists())
        self.assertEqual(len(list(self.root.glob(".lora-manager-*.part"))), 1)

    def test_html_error_page_is_rejected(self):
        with self.assertRaises(lm.UserError):
            self.run_job([FakeResponse(b"<html>expired</html>")])
        self.assertEqual(list(self.root.glob("*.safetensors")), [])
        self.assertEqual(list(self.root.glob(".lora-manager-*.part")), [])

    def test_identical_existing_file_is_kept_and_different_one_renamed(self):
        body = safetensors_bytes()
        (self.root / "mira.safetensors").write_bytes(body)
        job, _ = self.run_job([FakeResponse(body)])
        self.assertEqual(job.note, "Already downloaded")
        other = safetensors_bytes(("lora_te.lora_down.weight",))
        job, _ = self.run_job([FakeResponse(other)])
        self.assertEqual(job.filename, "mira_1.safetensors")
        self.assertEqual((self.root / "mira.safetensors").read_bytes(), body)

    def test_download_refused_without_free_space_headroom(self):
        body = safetensors_bytes()
        usage = mock.Mock(free=len(body) + 10)
        with (
            mock.patch.object(lm.shutil, "disk_usage", return_value=usage),
            self.assertRaisesRegex(lm.UserError, "disk space"),
        ):
            self.run_job(
                [FakeResponse(body, headers={"Content-Length": str(len(body))})]
            )
        self.assertFalse((self.root / "mira.safetensors").exists())

    def test_non_lora_is_saved_with_a_warning(self):
        job, _ = self.run_job([FakeResponse(safetensors_bytes(("bert.weight",)))])
        self.assertIn("does not look like a LoRA", job.note)


class LibraryTests(ManagerTestCase):
    def test_listing_tracks_files_and_skips_hidden_and_symlinks(self):
        (self.root / "a.safetensors").write_bytes(safetensors_bytes())
        (self.root / "sub").mkdir()
        (self.root / "sub" / "b.safetensors").write_bytes(safetensors_bytes())
        (self.root / ".civitai-1-x.part").write_bytes(b"x")
        (self.root / "notes.txt").write_text("x")
        (self.root / "old.pt").write_bytes(b"x")
        os.symlink(self.root / "a.safetensors", self.root / "link.safetensors")
        listing = self.manager.library.list()
        self.assertEqual(
            sorted(item["path"] for item in listing["items"]),
            ["a.safetensors", "old.pt", "sub/b.safetensors"],
        )
        self.assertTrue(all(item["pending"] for item in listing["items"]))

    def test_enrichment_hashes_and_caches_civitai_metadata(self):
        path = self.root / "a.safetensors"
        path.write_bytes(safetensors_bytes())
        self.manager.library.list()
        version = version_payload(
            2,
            [21],
            [{"url": "https://image.civitai.com/k/u/original=true/1.jpeg"}],
        )
        version["model"] = {"name": "Found It"}
        version["trainedWords"] = ["trig"]
        response = FakeResponse(b"", 200)
        response.json = lambda: version
        response.raise_for_status = lambda: None
        with mock.patch.object(
            self.manager.session, "get", return_value=response
        ) as get:
            self.manager.library.enrich_pending()
        self.assertIn(lm.sha256_file(path), get.call_args.args[0])
        item = self.manager.library.list()["items"][0]
        self.assertFalse(item["pending"])
        self.assertEqual(item["civitai"]["modelName"], "Found It")
        self.assertEqual(item["civitai"]["trainedWords"], ["trig"])
        # A second pass uses the cache and makes no request.
        with mock.patch.object(self.manager.session, "get") as get:
            self.manager.library.enrich_pending()
        get.assert_not_called()

    def test_hash_failure_is_an_error_not_pending_forever(self):
        (self.root / "a.safetensors").write_bytes(safetensors_bytes())
        self.manager.library.list()
        with mock.patch.object(
            lm, "sha256_file", side_effect=PermissionError("denied")
        ):
            self.manager.library.enrich_pending()
        item = self.manager.library.list()["items"][0]
        self.assertFalse(item["pending"])
        self.assertTrue(item["lookupError"])

    def test_active_download_queue_is_capped(self):
        request = {
            "kind": "civitai",
            "modelId": 10,
            "versionId": 20,
            "files": [{"id": 21, "name": "a.safetensors"}],
        }
        for _ in range(lm.MAX_ACTIVE_JOBS):
            self.manager.enqueue(request)
        with self.assertRaisesRegex(lm.UserError, "Too many downloads"):
            self.manager.enqueue(request)

    def test_retry_queues_a_failed_job_once(self):
        job = lm.Job(
            id="b" * 12, kind="direct", filename="x", request={}, status="failed"
        )
        self.manager.jobs[job.id] = job
        self.manager.retry(job.id)
        with self.assertRaises(lm.UserError):
            self.manager.retry(job.id)
        self.assertEqual(self.manager.queue.qsize(), 1)

    def test_unknown_hash_is_remembered_as_not_found(self):
        (self.root / "a.safetensors").write_bytes(safetensors_bytes())
        self.manager.library.list()
        with mock.patch.object(
            self.manager.session, "get", return_value=FakeResponse(b"", 404)
        ):
            self.manager.library.enrich_pending()
        item = self.manager.library.list()["items"][0]
        self.assertFalse(item["pending"])
        self.assertIsNone(item["civitai"])

    def test_changed_file_is_looked_up_again(self):
        path = self.root / "a.safetensors"
        path.write_bytes(safetensors_bytes())
        self.manager.library.record(path, "A" * 64)
        path.write_bytes(safetensors_bytes(("x.lora_up.weight", "y.lora_up.weight")))
        item = self.manager.library.list()["items"][0]
        self.assertTrue(item["pending"])
        self.assertIsNone(self.manager.library.index["a.safetensors"]["sha256"])

    def test_delete_is_confined_to_the_lora_folder(self):
        (self.root / "a.safetensors").write_bytes(b"x")
        outside = Path(self.tmp.name) / "outside.safetensors"
        outside.write_bytes(b"x")
        os.symlink(outside, self.root / "link.safetensors")
        library = self.manager.library
        (self.root / ".civitai-1-abc.part").write_bytes(b"x")
        (self.root / "notes.txt").write_bytes(b"x")
        (self.root / ".hidden.safetensors").write_bytes(b"x")
        for bad in (
            "../outside.safetensors",
            "link.safetensors",
            ".lora-manager/index.json",
            ".civitai-1-abc.part",
            "notes.txt",
            ".hidden.safetensors",
        ):
            with self.assertRaises(lm.UserError):
                library.delete(bad)
        self.assertTrue(outside.exists())
        library.delete("a.safetensors")
        self.assertFalse((self.root / "a.safetensors").exists())


class DetailsTests(ManagerTestCase):
    def test_non_civitai_file_details_and_card_trigger(self):
        (self.root / "mira.safetensors").write_bytes(
            trainer_lora(
                {"modelspec.trigger_phrase": "m1ra woman", "ss_network_dim": "16"}
            )
        )
        item = self.manager.library.list()["items"][0]
        self.assertEqual(item["trigger"], "m1ra woman")
        details = self.manager.library.details("mira.safetensors")
        self.assertIsNone(details["civitai"])
        self.assertIsNone(details["extras"])
        self.assertEqual(details["file"]["filename"], "mira.safetensors")
        self.assertIn({"label": "Rank", "value": "16"}, details["training"]["facts"])

    def test_civitai_extras_fetched_once_then_cached(self):
        path = self.root / "a.safetensors"
        path.write_bytes(safetensors_bytes())
        sha = lm.sha256_file(path)
        self.manager.library.record(path, sha)
        self.manager.library.write_meta(
            sha, {"found": True, "modelId": 10, "versionId": 20, "modelName": "M"}
        )
        version = {
            "id": 20,
            "description": "<p>v</p>",
            "images": [
                {
                    "url": "https://image.civitai.com/k/a/original=true/1.jpeg",
                    "type": "image",
                }
            ],
        }
        model = {
            "id": 10,
            "description": "<p>about</p>",
            "creator": {"username": "maker"},
            "stats": {"downloadCount": 5},
        }

        def fake_get(url, **kwargs):
            response = FakeResponse(b"", 200)
            response.json = lambda: version if "model-versions/20" in url else model
            response.raise_for_status = lambda: None
            return response

        with mock.patch.object(
            self.manager.session, "get", side_effect=fake_get
        ) as get:
            first = self.manager.library.details("a.safetensors")
            second = self.manager.library.details("a.safetensors")
        self.assertEqual(get.call_count, 2)  # version + model, once
        self.assertEqual(first["extras"], second["extras"])
        self.assertEqual(first["extras"]["creator"], "maker")
        self.assertEqual(first["extras"]["description"], "<p>about</p>")
        self.assertEqual(len(first["extras"]["media"]), 1)

    def test_civitai_failure_is_reported_not_raised(self):
        path = self.root / "a.safetensors"
        path.write_bytes(safetensors_bytes())
        sha = lm.sha256_file(path)
        self.manager.library.record(path, sha)
        self.manager.library.write_meta(
            sha, {"found": True, "modelId": 10, "versionId": 20}
        )
        with mock.patch.object(
            self.manager.session, "get", side_effect=lm.requests.ConnectionError("down")
        ):
            details = self.manager.library.details("a.safetensors")
        self.assertIsNone(details["extras"])
        self.assertIn("Couldn't load details", details["extrasError"])

    def test_details_path_is_confined(self):
        (self.root / ".hidden.safetensors").write_bytes(b"x")
        for bad in (
            "../x.safetensors",
            ".hidden.safetensors",
            ".lora-manager/index.json",
            "missing.safetensors",
        ):
            with self.assertRaises(lm.UserError):
                self.manager.library.details(bad)


class TokenTests(ManagerTestCase):
    def test_token_sources(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.manager.token_source(), "none")
            self.manager.set_token("abc123")
            self.assertEqual(self.manager.token_source(), "session")
            self.assertEqual(self.manager.token(), "abc123")
            self.manager.set_token("")
            self.assertEqual(self.manager.token_source(), "none")
        with mock.patch.dict(os.environ, {"CIVITAI_TOKEN": "envtok"}, clear=True):
            self.assertEqual(self.manager.token_source(), "env")
            self.assertEqual(self.manager.token(), "envtok")
        with self.assertRaises(lm.UserError):
            self.manager.set_token("has spaces in it")


class HttpTests(ManagerTestCase):
    def setUp(self):
        super().setUp()
        self.server = lm.build_server("127.0.0.1", 0, self.manager)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def test_status_never_returns_the_token(self):
        with mock.patch.dict(os.environ, {"CIVITAI_TOKEN": "secret-token"}):
            status, data = self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["token"], "env")
        self.assertNotIn(b"secret-token", data)

    def test_writes_require_json_and_a_sane_length(self):
        status, _ = self.request("POST", "/api/token", "token=x")
        self.assertEqual(status, 415)
        self.assertEqual(self.manager.session_token, "")
        for bad in ("-1", "abc"):
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            connection.putrequest("POST", "/api/token")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", bad)
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 400, bad)
            connection.close()

    def test_cross_site_requests_are_refused(self):
        body = json.dumps({"token": "attacker"})
        # A media type that only contains application/json needs no preflight.
        for content_type in ("text/plain; x=application/json", "text/plain"):
            status, _ = self.request(
                "POST", "/api/token", body, {"Content-Type": content_type}
            )
            self.assertEqual(status, 415, content_type)
        for site in ("cross-site", "same-site"):
            status, _ = self.request(
                "POST",
                "/api/token",
                body,
                {"Content-Type": "application/json", "Sec-Fetch-Site": site},
            )
            self.assertEqual(status, 403, site)
        self.assertEqual(self.manager.session_token, "")
        status, _ = self.request(
            "POST",
            "/api/token",
            json.dumps({"token": "mine"}),
            {
                "Content-Type": "application/json; charset=utf-8",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.manager.session_token, "mine")

    def test_security_headers(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request("GET", "/")
        response = connection.getresponse()
        response.read()
        policy = response.getheader("Content-Security-Policy")
        connection.close()
        self.assertIn("script-src 'self'", policy)
        self.assertIn("frame-ancestors 'self'", policy)
        self.assertIn("media-src https://*.civitai.com", policy)
        self.assertNotIn("unsafe-inline", policy)

    def test_proxy_origin_differing_from_host_is_accepted(self):
        # Behind RunPod's proxy the browser's Origin is the proxy host while
        # the server may see another Host; that must not block the page.
        status, _ = self.request(
            "POST",
            "/api/token",
            json.dumps({"token": "abc123"}),
            {
                "Content-Type": "application/json",
                "Origin": "https://podid-8190.proxy.runpod.net",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.manager.session_token, "abc123")

    def test_static_files_and_traversal(self):
        status, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"LoRA Manager", data)
        for path in ("/app.js", "/app.css"):
            self.assertEqual(self.request("GET", path)[0], 200)
        for path in ("/../lora_manager.py", "/%2e%2e/lora_manager.py", "/x/../app.js"):
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_details_endpoint(self):
        (self.root / "a.safetensors").write_bytes(safetensors_bytes())
        status, data = self.request("GET", "/api/loras/details?path=a.safetensors")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["file"]["filename"], "a.safetensors")
        status, _ = self.request("GET", "/api/loras/details?path=..%2Fetc.safetensors")
        self.assertEqual(status, 400)

    def test_errors_are_json(self):
        status, data = self.request(
            "POST",
            "/api/resolve",
            json.dumps({"link": "http://example.com/a.safetensors"}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        self.assertIn("https", json.loads(data)["error"])


if __name__ == "__main__":
    unittest.main()
