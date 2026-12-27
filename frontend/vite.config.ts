import {
  createReadStream,
  cpSync,
  existsSync,
  mkdirSync,
  statSync,
} from "node:fs";
import { dirname, isAbsolute, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const configDir = dirname(fileURLToPath(import.meta.url));
const pdfjsResourceDirs = {
  cmaps: resolve(configDir, "node_modules/pdfjs-dist/cmaps"),
  standard_fonts: resolve(configDir, "node_modules/pdfjs-dist/standard_fonts"),
};

function pdfjsStaticResources(): Plugin {
  let outputDir = "";
  let isBuild = false;
  return {
    name: "pdfjs-static-resources",
    configResolved(config) {
      outputDir = config.build.outDir;
      isBuild = config.command === "build";
    },
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        let pathname;
        try {
          pathname = decodeURIComponent(
            new URL(request.url || "/", "http://vite.local").pathname,
          );
        } catch {
          next();
          return;
        }
        const match = pathname.match(
          /^\/assets\/(cmaps|standard_fonts)\/(.+)$/,
        );
        if (!match) {
          next();
          return;
        }
        const [, kind, requestedPath] = match;
        const resourceRoot = pdfjsResourceDirs[kind];
        const resourcePath = resolve(resourceRoot, requestedPath);
        const pathFromRoot = relative(resourceRoot, resourcePath);
        if (
          pathFromRoot.startsWith("..") ||
          isAbsolute(pathFromRoot) ||
          !existsSync(resourcePath)
        ) {
          response.statusCode = 404;
          response.end("Not found");
          return;
        }
        try {
          if (!statSync(resourcePath).isFile()) {
            response.statusCode = 404;
            response.end("Not found");
            return;
          }
          response.setHeader("Content-Type", "application/octet-stream");
          createReadStream(resourcePath).pipe(response);
        } catch {
          next();
        }
      });
    },
    closeBundle() {
      if (!isBuild) return;
      for (const [name, sourceDir] of Object.entries(pdfjsResourceDirs)) {
        const targetDir = resolve(outputDir, "assets", name);
        mkdirSync(targetDir, { recursive: true });
        cpSync(sourceDir, targetDir, { recursive: true });
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), pdfjsStaticResources()],
  base: "./",
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "../exercise_extractor/web/dist", emptyOutDir: true },
});
