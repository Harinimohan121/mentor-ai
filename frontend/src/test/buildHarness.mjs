/**
 * Bundles the render harness so Node can import it.
 *
 * Node strips types from .ts on its own but does not transform JSX, so
 * the components have to go through the bundler the project already
 * builds with. Rolldown ships inside Vite — nothing new is installed —
 * and React stays external so the harness uses the same react-dom the
 * application does.
 *
 * The output lands in node_modules/.tmp beside the tsbuildinfo files,
 * which is already ignored, so nothing generated here reaches the repo.
 */

import { mkdir, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { rolldown } from "rolldown";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..", "..");
const out = resolve(root, "node_modules", ".tmp", "render-harness.mjs");

let building;

/** Build once per process, however many test files ask for it. */
export function harness() {
  building ??= (async () => {
    const bundle = await rolldown({
      input: resolve(here, "harness.tsx"),
      platform: "node",
      // JSX needs no option: rolldown transforms it by default, which
      // is how the application itself is built.
      external: [/^react/, /^node:/],
    });
    const { output } = await bundle.generate({ format: "esm" });
    await mkdir(dirname(out), { recursive: true });
    await writeFile(out, output[0].code, "utf8");
    return import(pathToFileURL(out).href);
  })();

  return building;
}
