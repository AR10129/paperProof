// Runs the pipeline beside the page, so that the page stays usable, and can be stopped if it takes too long.
import { startEngine } from "./engine";

const base = new URL("engine/", self.name); // the page passes its own address as the name
const engine = (async () => {
  const [pyodide, zip] = await Promise.all([
    import(/* @vite-ignore */ new URL("pyodide.mjs", base).href),
    fetch(new URL("engine.zip", base)).then((r) => {
      if (!r.ok) throw new Error(`engine.zip: ${r.status}`);
      return r.arrayBuffer();
    }),
  ]);
  return startEngine(pyodide, base.href, zip);
})();
engine.then(
  () => postMessage({ ready: true }),
  (e) => postMessage({ error: String(e) }),
);

onmessage = async (e: MessageEvent<string>) => {
  try {
    postMessage({ result: (await engine)(e.data) });
  } catch (err) {
    postMessage({ error: String(err) });
  }
};
