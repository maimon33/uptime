import re
import shutil
import subprocess

import pytest

HARNESS = r"""
const vm = require('vm');
const fs = require('fs');
const handler = {
  get(target, prop) {
    if (prop === Symbol.toPrimitive) return () => '';
    if (prop === Symbol.iterator) return function* () {};
    if (prop === 'then') return undefined;
    return stub;
  },
  apply() { return stub; },
  construct() { return stub; },
  set() { return true; },
};
const stub = new Proxy(function () {}, handler);
const storage = { getItem: () => null, setItem() {}, removeItem() {} };
const globals = {
  document: stub, location: stub, navigator: stub, history: stub,
  sessionStorage: storage, localStorage: storage,
  fetch: () => new Promise(() => {}), alert() {}, confirm: () => false, window: globalThis,
};
for (const [name, value] of Object.entries(globals)) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
}
const referenceErrors = [];
process.on('unhandledRejection', e => { if (e instanceof ReferenceError) referenceErrors.push(e.message); });
const script = fs.readFileSync(process.argv[2], 'utf8');
try {
  vm.runInThisContext(script);
} catch (e) {
  if (e instanceof ReferenceError) referenceErrors.push('load: ' + e.message);
}
try {
  vm.runInThisContext("PANES.forEach(tab => { try { show(tab); } catch (e) { if (e instanceof ReferenceError) throw e; } })");
} catch (e) {
  referenceErrors.push('tabs: ' + e.message);
}
setTimeout(() => {
  console.log(JSON.stringify(referenceErrors));
  process.exit(0);
}, 200);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("cloudflare_secret", ["", "secret"])
def test_admin_page_js_has_no_reference_errors(mgmt, tmp_path, monkeypatch, cloudflare_secret):
    monkeypatch.setattr(mgmt, "CLOUDFLARE_ORIGIN_SECRET", cloudflare_secret)
    monkeypatch.setattr(mgmt, "_embedded_monitor_source_sha", lambda: "")
    page = mgmt._admin_page()
    script = tmp_path / "admin.js"
    script.write_text("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS)
    result = subprocess.run(["node", str(harness), str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "[]"
