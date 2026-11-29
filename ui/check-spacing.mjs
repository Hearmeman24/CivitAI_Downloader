// Fails when the page uses a spacing/size utility that is not on the scale in
// tailwind.config.js. Tailwind silently drops such classes (they generate no
// CSS), which is how uneven spacing slips in. Run: node ui/check-spacing.mjs
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const files = ['index.html', 'app.js'].map((name) => join(here, '..', 'lora_manager_static', name));
const scale = new Set(['0', 'px', '1', '2', '3', '4', '6', '8', '12', '16']);
const prefixes = [
  'p', 'px', 'py', 'pt', 'pb', 'pl', 'pr', 'm', 'mx', 'my', 'mt', 'mb', 'ml', 'mr',
  'gap', 'gap-x', 'gap-y', 'space-x', 'space-y', 'w', 'h', 'min-w', 'min-h', 'max-w', 'max-h',
  'top', 'left', 'right', 'bottom', 'inset', 'inset-x', 'inset-y', 'translate-x', 'translate-y',
];
const pattern = new RegExp(`(?<![\\w-])-?(${prefixes.join('|')})-(\\d+(?:\\.\\d+)?|\\[[^\\]]+\\])(?![\\w.-])`, 'g');

let failures = 0;
for (const file of files) {
  readFileSync(file, 'utf8').split('\n').forEach((line, index) => {
    for (const match of line.matchAll(pattern)) {
      const value = match[2];
      if (value.startsWith('[') || !scale.has(value)) {
        failures += 1;
        console.error(`${file.split('/').slice(-1)[0]}:${index + 1}: "${match[0]}" is off the spacing scale (${[...scale].join(', ')})`);
      }
    }
  });
}
if (failures) process.exit(1);
console.log('spacing: every value is on the scale');
