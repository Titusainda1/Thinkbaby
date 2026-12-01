import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { controllerPath } from "@mercuryworkshop/scramjet-controller/path";
import { scramjetPath } from "@mercuryworkshop/scramjet/path";
import { defineConfig, normalizePath } from "vite";
import { viteStaticCopy } from "vite-plugin-static-copy";

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export default defineConfig({
  root: projectRoot,
  plugins: [
    viteStaticCopy({
      targets: [
        {
          src: `${normalizePath(scramjetPath)}/scramjet.js`,
          dest: ".",
          rename: { stripBase: true },
        },
        {
          src: `${normalizePath(scramjetPath)}/scramjet.wasm`,
          dest: ".",
          rename: { stripBase: true },
        },
        {
          src: `${normalizePath(controllerPath)}/controller.api.js`,
          dest: "controller",
          rename: { stripBase: true },
        },
        {
          src: `${normalizePath(controllerPath)}/controller.inject.js`,
          dest: "controller",
          rename: { stripBase: true },
        },
        {
          src: `${normalizePath(controllerPath)}/controller.sw.js`,
          dest: "controller",
          rename: { stripBase: true },
        },
      ],
    }),
  ],
  build: {
    outDir: resolve(projectRoot, "static/scramjet"),
    emptyOutDir: true,
    rollupOptions: {
      input: resolve(projectRoot, "browser_proxy/main.js"),
      output: {
        entryFileNames: "browser-games.js",
      },
    },
  },
});
