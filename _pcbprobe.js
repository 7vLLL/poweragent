await new Promise(s => setTimeout(s, 3000));
const out = { steps: [], errors: [] };
try {
  const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  out.pageCount = (pages || []).length;
  if (pages && pages.length) {
    await eda.dmt_EditorControl.openDocument(pages[0].uuid);
    out.steps.push('open sch page');
    await new Promise(s => setTimeout(s, 2500));
    try {
      out.schImport = String(await eda.sch_Document.importChanges());
      out.steps.push('sch importChanges');
    } catch (e) { out.errors.push('sch import: ' + String(e).slice(0, 140)); }
    await new Promise(s => setTimeout(s, 6000));
  }
  const infos = await eda.dmt_Pcb.getAllPcbsInfo();
  out.pcbs = (infos || []).map(p => p.name);
  if (infos && infos.length) {
    await eda.dmt_EditorControl.openDocument(infos[0].uuid);
    await new Promise(s => setTimeout(s, 3000));
    const comps = await eda.pcb_PrimitiveComponent.getAll();
    out.componentCount = (comps || []).length;
    out.sample = (comps || []).slice(0, 5).map(c => c.designator || c.primitiveId);
    try {
      const rats = await eda.pcb_Document.getRatlines();
      out.ratlineCount = Array.isArray(rats) ? rats.length : typeof rats;
    } catch (e) { out.errors.push('ratlines: ' + String(e).slice(0, 100)); }
  }
} catch (e) { out.errors.push('outer: ' + String(e).slice(0, 140)); }
return JSON.stringify(out).slice(0, 2000);
