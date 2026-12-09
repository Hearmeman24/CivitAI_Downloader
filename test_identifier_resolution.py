#!/usr/bin/env python3
"""Behavior checks for CivitAI model/version/file identifier resolution."""

import hashlib
import io
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

import download_with_aria as dwa

MODEL_ID = "2834417"
VERSION_ID = "3268303"
FILE_ID = "3152083"
FILENAME = "HMNSFW-AIO-V2.5.safetensors"
FILE_BYTES = b"model payload"
FILE_SHA256 = hashlib.sha256(FILE_BYTES).hexdigest().upper()


def version_data(model_id=MODEL_ID, version_id=VERSION_ID, file_id=FILE_ID):
    return {
        "id": int(version_id),
        "modelId": int(model_id),
        "name": "V2.5",
        "model": {"name": "HMNSFW - AIO Sex LoRA", "type": "LORA"},
        "files": [
            {
                "id": int(file_id),
                "name": FILENAME,
                "type": "Model",
                "primary": True,
                "metadata": {"format": "SafeTensor", "fp": "fp16"},
                "sizeKB": len(FILE_BYTES) / 1024,
                "hashes": {"SHA256": FILE_SHA256},
            }
        ],
    }


def model_data(model_id=MODEL_ID, version_id=VERSION_ID):
    return {
        "id": int(model_id),
        "name": "HMNSFW - AIO Sex LoRA",
        "modelVersions": [{"id": int(version_id), "name": "V2.5"}],
    }


class ParseIdentifierTests(unittest.TestCase):
    def assert_reference(self, raw, model=None, version=None, file_id=None, kind=None):
        ref = dwa.parse_civitai_reference(raw)
        self.assertEqual(ref.model_id, model)
        self.assertEqual(ref.version_id, version)
        self.assertEqual(ref.file_id, file_id)
        if kind is not None:
            self.assertEqual(ref.kind, kind)

    def test_full_air_and_short_air_keep_exact_file_identity(self):
        self.assert_reference(
            "urn:air:minimaxh3:lora:civitai:2834417@3268303+3152083",
            MODEL_ID,
            VERSION_ID,
            FILE_ID,
            "air",
        )
        self.assert_reference(
            "civitai:2834417@3268303+3152083",
            MODEL_ID,
            VERSION_ID,
            FILE_ID,
            "air",
        )
        self.assert_reference(
            "2834417@3268303+3152083",
            MODEL_ID,
            VERSION_ID,
            FILE_ID,
            "air",
        )

    def test_civitai_page_and_download_urls_are_accepted(self):
        self.assert_reference(
            "https://civitai.com/models/2834417/hmnsfw?modelVersionId=3268303",
            MODEL_ID,
            VERSION_ID,
            None,
            "version",
        )
        self.assert_reference(
            "https://civitai.com/api/download/models/3268303?fileId=3152083",
            None,
            VERSION_ID,
            FILE_ID,
            "version",
        )

    def test_explicit_prefixes_and_bare_number_are_accepted(self):
        self.assert_reference("model:2834417", MODEL_ID, None, None, "model")
        self.assert_reference("version:3268303", None, VERSION_ID, None, "version")
        self.assert_reference("3268303", None, VERSION_ID, None, "auto")
        self.assert_reference("3268303+3152083", None, VERSION_ID, FILE_ID, "version")
        self.assert_reference("civitai:3268303", None, VERSION_ID, None, "auto")

    def test_bad_or_context_free_file_input_is_rejected_locally(self):
        for raw in ("", "not-an-id", "file:3152083", "2834417@3268303+nope"):
            with self.subTest(raw=raw), self.assertRaises(dwa.IdentifierError):
                dwa.parse_civitai_reference(raw)


class ResolveIdentifierTests(unittest.TestCase):
    def downloader(self):
        return dwa.CivitAIDownloader(
            token="test-token",
            output_dir=tempfile.mkdtemp(),
            logger=dwa.StructuredLogger(io.StringIO()),
        )

    def test_model_id_resolves_to_default_version_and_primary_file(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: model_data() if value == MODEL_ID else None
        dl._fetch_version = lambda value: (
            version_data() if value == VERSION_ID else None
        )

        resolved = dl.resolve_identifier("model:2834417")

        self.assertEqual(resolved.model_id, MODEL_ID)
        self.assertEqual(resolved.version_id, VERSION_ID)
        self.assertEqual(resolved.file_id, FILE_ID)
        self.assertEqual(resolved.filename, FILENAME)

    def test_version_id_resolves_to_its_primary_file(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        dl._fetch_version = lambda value: (
            version_data() if value == VERSION_ID else None
        )

        resolved = dl.resolve_identifier("version:3268303")

        self.assertEqual(resolved.model_id, MODEL_ID)
        self.assertEqual(resolved.version_id, VERSION_ID)
        self.assertEqual(resolved.file_id, FILE_ID)

    def test_full_air_selects_and_validates_the_exact_file(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        dl._fetch_version = lambda value: (
            version_data() if value == VERSION_ID else None
        )

        resolved = dl.resolve_identifier(
            "urn:air:minimaxh3:lora:civitai:2834417@3268303+3152083"
        )

        self.assertEqual(resolved.file_id, FILE_ID)
        self.assertEqual(resolved.filename, FILENAME)

    def test_generic_version_name_is_replaced_by_the_uploaded_name(self):
        # The model-versions endpoint can list a file as "LoRA.safetensors"
        # while the models endpoint has the name the author uploaded.
        dl = self.downloader()
        generic = version_data()
        generic["files"][0]["name"] = "LoRA.safetensors"
        model = model_data()
        model["modelVersions"][0]["files"] = [
            {
                "id": int(FILE_ID),
                "name": FILENAME,
                "hashes": {"SHA256": FILE_SHA256},
            }
        ]
        fetched = []
        dl._fetch_version = lambda value: generic if value == VERSION_ID else None

        def fetch_model(value):
            fetched.append(value)
            return model if value == MODEL_ID else None

        dl._fetch_model = fetch_model

        self.assertEqual(dl.resolve_identifier("version:3268303").filename, FILENAME)
        self.assertEqual(dl.resolve_identifier("model:2834417").filename, FILENAME)
        # The model lookup is reused, not repeated, for a model link.
        self.assertEqual(fetched, [MODEL_ID, MODEL_ID])

    def test_uploaded_name_needs_the_same_file_and_hash(self):
        dl = self.downloader()
        generic = version_data()
        generic["files"][0]["name"] = "LoRA.safetensors"
        model = model_data()
        model["modelVersions"][0]["files"] = [
            {"id": int(FILE_ID), "name": FILENAME, "hashes": {"SHA256": "0" * 64}},
            {"id": 1, "name": "other.safetensors", "hashes": {"SHA256": FILE_SHA256}},
        ]
        dl._fetch_version = lambda value: generic
        dl._fetch_model = lambda value: model

        resolved = dl.resolve_identifier("version:3268303")

        self.assertEqual(resolved.filename, "HMNSFW-AIO_Sex_LoRA_V2.5.safetensors")

    def test_uploaded_name_lookup_failure_falls_back_to_derived_name(self):
        dl = self.downloader()
        generic = version_data()
        generic["files"][0]["name"] = "LoRA.safetensors"
        dl._fetch_version = lambda value: generic

        def unavailable(value):
            raise dwa.MetadataError("could not fetch CivitAI model")

        dl._fetch_model = unavailable

        resolved = dl.resolve_identifier("version:3268303")

        self.assertEqual(resolved.filename, "HMNSFW-AIO_Sex_LoRA_V2.5.safetensors")

    def test_generic_upload_names_are_named_after_model_and_version(self):
        # When no uploaded name can be found either, saving every such file as
        # "LoRA.safetensors" would make every LoRA fight over one path.
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        generic = version_data()
        generic["files"][0]["name"] = "LoRA.safetensors"
        other = version_data(model_id="2846342", version_id="3252213")
        other["name"] = "V1 - Stills only"
        other["model"]["name"] = "HMPussy - Pussy/Anus LoRA for MiniMax H3"
        other["files"][0]["name"] = "LoRA.safetensors"
        versions = {VERSION_ID: generic, "3252213": other}
        dl._fetch_version = versions.get

        first = dl.resolve_identifier("version:3268303")
        second = dl.resolve_identifier("version:3252213")

        self.assertEqual(first.filename, "HMNSFW-AIO_Sex_LoRA_V2.5.safetensors")
        self.assertEqual(
            second.filename,
            "HMPussy-Pussy_Anus_LoRA_for_MiniMax_H3_V1-Stills_only.safetensors",
        )

    def test_descriptive_upload_names_are_kept(self):
        name = dwa.CivitAIDownloader._local_filename
        data = version_data()
        for api_name in (FILENAME, "sharon_v1.safetensors", "my_lora_v2.pt"):
            with self.subTest(api_name=api_name):
                self.assertEqual(name(api_name, data, MODEL_ID, VERSION_ID), api_name)

    def test_derived_names_are_safe_bounded_and_fall_back_to_ids(self):
        name = dwa.CivitAIDownloader._local_filename
        long_model = {"name": "v9", "model": {"name": "Long " * 100}}
        derived = name("pytorch_lora_weights.safetensors", long_model, "1", "2")
        self.assertTrue(derived.endswith("_v9.safetensors"))
        self.assertLessEqual(
            len(derived.encode("utf-8")), dwa.MAX_DERIVED_STEM_BYTES + 12
        )
        nameless = {"name": "v1", "model": {}}
        self.assertEqual(
            name("model.safetensors", nameless, "11", "22"),
            "civitai_11_22.safetensors",
        )
        for model_name in ("../../etc", 'a<b>:"c|?*', "   "):
            with self.subTest(model_name=model_name):
                data = {"name": "v1", "model": {"name": model_name}}
                result = name("LoRA.safetensors", data, "11", "22")
                self.assertEqual(
                    dwa.CivitAIDownloader._validated_filename(result), result
                )

    def test_air_rejects_a_model_or_file_that_does_not_belong_to_version(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        dl._fetch_version = lambda value: version_data()

        with self.assertRaisesRegex(dwa.IdentifierError, "belongs to model"):
            dl.resolve_identifier("civitai:999@3268303+3152083")
        with self.assertRaisesRegex(dwa.IdentifierError, "file 999"):
            dl.resolve_identifier("civitai:2834417@3268303+999")

    def test_missing_published_sha256_fails_closed(self):
        dl = self.downloader()
        unverified = version_data()
        unverified["files"][0]["hashes"] = {}
        dl._fetch_version = lambda value: unverified

        with self.assertRaisesRegex(dwa.IntegrityError, "no valid SHA-256"):
            dl.resolve_identifier("version:3268303")

    def test_unambiguous_bare_model_or_version_ids_just_work(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: model_data() if value == MODEL_ID else None
        dl._fetch_version = lambda value: (
            version_data() if value in (MODEL_ID, VERSION_ID) else None
        )

        # VERSION_ID exists only as a version.
        resolved_version = dl.resolve_identifier(VERSION_ID)
        self.assertEqual(resolved_version.version_id, VERSION_ID)

        # MODEL_ID exists as both in this fixture, so it must not guess.
        with self.assertRaisesRegex(
            dwa.IdentifierError, "both a model ID and a version ID"
        ):
            dl.resolve_identifier(MODEL_ID)

        # When the same model ID is not also a version, it resolves its default.
        dl._fetch_version = lambda value: (
            version_data() if value == VERSION_ID else None
        )
        resolved_model = dl.resolve_identifier(MODEL_ID)
        self.assertEqual(resolved_model.version_id, VERSION_ID)

    def test_unknown_bare_number_explains_the_file_id_limitation(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        dl._fetch_version = lambda value: None

        with self.assertRaisesRegex(dwa.IdentifierError, "could not find"):
            dl.resolve_identifier(FILE_ID)
        with self.assertRaisesRegex(dwa.IdentifierError, "fileId|file ID"):
            dl.resolve_identifier(FILE_ID)

    def test_version_plus_file_shorthand_selects_exact_file(self):
        dl = self.downloader()
        dl._fetch_model = lambda value: None
        dl._fetch_version = lambda value: (
            version_data() if value == VERSION_ID else None
        )

        resolved = dl.resolve_identifier(f"{VERSION_ID}+{FILE_ID}")

        self.assertEqual(resolved.version_id, VERSION_ID)
        self.assertEqual(resolved.file_id, FILE_ID)
        self.assertEqual(resolved.filename, FILENAME)

    def test_exact_file_download_uses_civitai_file_id_selector(self):
        dl = self.downloader()
        dl.resolve_identifier = lambda value: dwa.ResolvedCivitAIResource(
            original=value,
            model_id=MODEL_ID,
            version_id=VERSION_ID,
            file_id=FILE_ID,
            filename=FILENAME,
            size_bytes=len(FILE_BYTES),
            sha256=FILE_SHA256,
            file_type="Model",
            file_format="SafeTensor",
        )
        calls = []

        def fake_resolve(url):
            calls.append(url)
            return "https://files.example/signed"

        def fake_aria(cmd, source):
            out_name = next(
                item.split("=", 1)[1] for item in cmd if item.startswith("--out=")
            )
            (dl.output_dir / out_name).write_bytes(FILE_BYTES)
            return dwa.AriaResult(0, ())

        dl._resolve_download_url = fake_resolve
        dl._run_aria2c = fake_aria

        ok, path = dl.download_with_aria2("civitai:2834417@3268303+3152083", None)

        self.assertTrue(ok)
        self.assertEqual(path.name, FILENAME)
        self.assertEqual(len(calls), 1)
        parsed = urlparse(calls[0])
        self.assertEqual(parsed.path, "/api/download/models/3268303")
        self.assertEqual(parse_qs(parsed.query)["fileId"], [FILE_ID])
        self.assertEqual(parse_qs(parsed.query)["token"], ["test-token"])


if __name__ == "__main__":
    unittest.main()
