import json, subprocess, time

def inv(s, js, t=90):
    p = subprocess.run(["lceda-pro","invoke","--session",s,"--ext-uuid","eda","--code",js],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=t)
    out = "\n".join(l for l in p.stdout.splitlines() if "node_bindings" not in l).strip()
    try: return json.loads(out)
    except Exception: return {"_raw": out[:300]}

o = subprocess.run(["lceda-pro","open","--headless","true"], capture_output=True, text=True, encoding="utf-8", errors="replace")
S = json.loads("\n".join(l for l in o.stdout.splitlines() if "node_bindings" not in l))["value"]["sessionId"]
time.sleep(3.5)

js1 = ('const n = "Ad" + Date.now().toString(36).slice(-5);'
       'const p = await eda.dmt_Project.createProject(n, n);'
       'await new Promise(s=>setTimeout(s,1200));'
       'await eda.dmt_Project.openProject(p);'
       'const b = await eda.dmt_Board.createBoard();'
       'const sch = await eda.dmt_Schematic.createSchematic(b);'
       'await new Promise(s=>setTimeout(s,900));'
       'const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();'
       'if (!pages || !pages.length) return JSON.stringify({err:"no page"});'
       'await eda.dmt_EditorControl.openDocument(pages[0].uuid);'
       'await new Promise(s=>setTimeout(s,800));'
       'return JSON.stringify({proj:n, page:pages[0].uuid});')
r1 = inv(S, js1)
print("step1:", str(r1)[:200])
try:
    info = json.loads(r1["value"])
except Exception:
    raise SystemExit

js2 = ('const hits = await eda.lib_Device.search("TPS54302DDCR_C316459", undefined, undefined, undefined, 3, 1);'
       'const h = hits[0];'
       'const res = await eda.sch_SourcePrimitiveComponent.add({libraryUuid: h.libraryUuid, name: h.name, x: 500, y: 400, rotation: 0, designator: "U1", properties: {Footprint: h.footprintName}});'
       'return JSON.stringify({res: res, fp: h.footprintName}).slice(0, 400);')
r2 = inv(S, js2)
print("step2:", str(r2)[:400])
print("PROJ:", info.get("proj"))
