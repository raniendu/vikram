import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  unlinkSync,
} from "node:fs";
import { fileURLToPath } from "node:url";

const client = fileURLToPath(new URL("../dist/client/", import.meta.url));
const target = fileURLToPath(
  new URL("../../src/vikram/web/static/", import.meta.url),
);
// Ship redistribution notices next to the self-hosted fonts and UI bundle.
for (const [dependency, name] of [
  ["@fontsource-variable/inter", "Inter"],
  ["@fontsource-variable/space-grotesk", "Space-Grotesk"],
  ["@phosphor-icons/react", "Phosphor"],
]) {
  const license = new URL(
    "../node_modules/" + dependency + "/LICENSE",
    import.meta.url,
  );
  cpSync(license, client + "/assets/" + name + "-LICENSE.txt");
}

// Drop only obsolete Vite outputs from earlier local builds.
if (existsSync(target + "/assets")) {
  for (const name of readdirSync(target + "/assets")) {
    if (
      (/^[\w.-]+-[\w-]{8}\.(?:js|css|woff2)$/.test(name) || name.endsWith("-LICENSE.txt")) &&
      !existsSync(client + "/assets/" + name)
    ) {
      unlinkSync(target + "/assets/" + name);
    }
  }
}
mkdirSync(target, { recursive: true });
cpSync(client, target, { recursive: true });
