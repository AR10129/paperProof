// Python in the browser with the text stages of the worker in it (pack_engine.py puts the files together).
interface Python {
  unpackArchive(buffer: ArrayBuffer, format: string): void;
  runPython(code: string): unknown;
  globals: { get(name: string): (pages: string) => string };
}
type Loader = { loadPyodide(o: { indexURL: string; env: Record<string, string> }): Promise<Python> };

/** Returns paperproof_worker.browser.run: words of the pages in, documents out, both as JSON. */
export async function startEngine(pyodide: Loader, indexURL: string, code: ArrayBuffer) {
  const env = { HOME: "/home/pyodide", PP_SCHEMAS_DIR: "/home/pyodide/schemas", RAPIDFUZZ_IMPLEMENTATION: "python" };
  const py = await pyodide.loadPyodide({ indexURL, env });
  py.unpackArchive(code, "zip");
  py.runPython("from paperproof_worker.browser import run");
  return py.globals.get("run");
}
