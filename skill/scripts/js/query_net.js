// 只读探针：读取「当前图页」的 JLCEDA 网表。
// 约束：不 save、不建/改/删任何图元；只调用查询类接口。
// 返回结构供 query_net.py 判定：page / tabs / netlen / netCount / nets / pins
await eda.dmt_Project.waitForReady();

var out = {
  page: null,
  tabs: [],
  netlen: 0,
  netSource: null,
  netCount: 0,
  nets: {},
  pins: {}
};

// 1. 当前图页（若为 null，说明图页未渲染，网表必然为空）
try {
  var pg = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
  if (pg) out.page = { name: pg.name || null, uuid: pg.uuid || null };
} catch (e) { out.pageErr = String(e && e.message); }

// 2. 分页清单（判定"图页是否真的被渲染"）
try {
  var tree = await eda.dmt_EditorControl.getSplitScreenTree();
  out.tabs = ((tree && tree.tabs) || []).map(function (t) {
    return t.title || t.name || String(t);
  });
} catch (e) { out.tabsErr = String(e && e.message); }

// 3. 网表：JLCEDA 格式是 JSON（version 2.0.0），没有 nets 键，须从 pinInfoMap 反推
var txt = '';
try {
  if (eda.sch_Netlist && eda.sch_Netlist.getNetlist) {
    txt = String((await eda.sch_Netlist.getNetlist('JLCEDA')) || '');
    out.netSource = 'sch_Netlist.getNetlist';
  }
} catch (e) { out.netErr = String(e && e.message); }
out.netlen = txt.length;

try {
  var root = JSON.parse(txt);
  var comps = root.components || {};
  var acc = {};
  Object.keys(comps).forEach(function (cid) {
    var c = comps[cid] || {};
    var des = (c.props && c.props.Designator) || cid;
    var pim = c.pinInfoMap || {};
    Object.keys(pim).forEach(function (num) {
      var v = pim[num];
      var net = (v && typeof v === 'object') ? (v.net || v.netName || '') : String(v || '');
      if (!net) return;
      acc[net] = acc[net] || [];
      acc[net].push(des + '-' + num);
    });
  });
  out.netCount = Object.keys(acc).length;
  Object.keys(acc).forEach(function (net) {
    out.nets[net] = acc[net].length;
    if (acc[net].length >= 2) out.pins[net] = acc[net];
  });
} catch (e) { out.parseErr = String(e && e.message); }

// 可选的原理图 DRC 使用当前画布，关闭 DRC 面板输出。
var options = typeof __CLI__ !== 'undefined' && __CLI__.args;
if (options && options.schematicDrc && out.page && out.page.name === options.page) {
  try {
    await eda.sch_Document.waitForAllDocsConsistent();
    var violations = await eda.sch_Drc.check(true, false, true);
    if (!Array.isArray(violations)) throw Error('DRC 未返回详细检查列表');
    out.schematicDrc = violations;
  } catch (e) {
    out.schematicDrcError = String(e && e.message);
  }
}

return JSON.stringify(out);
