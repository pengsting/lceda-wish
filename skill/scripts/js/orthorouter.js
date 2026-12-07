/* 正交通道路由器（schematic orthogonal channel router）
 *
 * 为什么需要它：原理图里两根不同网络的导线一旦重叠或交叉，在 EDA 里就是同一个电气节点，
 * 网表会把两个网络并成一个。手工折点（需求单里的 via）靠肉眼躲，器件一多就躲不干净。
 * 这里把"躲"变成可判定的事：每接一条线先列出若干正交候选通道，逐条做冲突判定
 * （压别人引脚？占别人门口？穿器件本体？撞已有导线？），只接受零冲突的那几条，
 * 再按 长度 + 拐点 + 拥挤度 取最优。
 *
 * 形状刻意限制在人工习惯的几种：直线 / L / Z（一次换道）/ 双 Z（两次换道）/ 外圈绕行。
 * 斜线和乱拐不生成——既不像人画的，也没法保证不压脚。
 *
 * 纯函数，不依赖 EDA：Node 里可直接跑测试，模板里直接内联。
 */
(function (root, factory) {
  var api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.ORTHO = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var EPS = 0.011;

  // +3V3 / +3.3V / 3.3V / VCC / VDD… 都算电源；小数点是必须支持的（画法里网名就叫 +3.3V）
  var SUPPLY = /^(?:\+?\d+(?:\.\d+)?V\d*|VCC(?:_\w+)?|VDD(?:_\w+)?|VBUS|VIN|VBT|AVDD|DVDD)$/i;
  var GROUND = /^(?:GND\w*|AGND|DGND|PGND|VSS\w*|0V)$/i;

  function netClass(name) {
    if (GROUND.test(String(name))) return 'ground';
    if (SUPPLY.test(String(name))) return 'supply';
    return 'signal';
  }

  function r2(v) { return Math.round(v * 100) / 100; }
  function kk(v) { return String(Math.round(v * 100) / 100); }

  /* ---------------------------------------------------------------- 几何工具 */

  function segments(line) {
    var out = [];
    for (var i = 0; i + 3 < line.length; i += 2) {
      out.push({ x1: line[i], y1: line[i + 1], x2: line[i + 2], y2: line[i + 3] });
    }
    return out;
  }

  function isHoriz(s) { return Math.abs(s.y1 - s.y2) < EPS; }

  function ptsToLine(pts) {
    var flat = [];
    for (var i = 0; i < pts.length; i++) flat.push(r2(pts[i].x), r2(pts[i].y));
    return flat;
  }

  function compactPts(pts) {
    var out = [], i;
    for (i = 0; i < pts.length; i++) {
      if (i && Math.abs(pts[i].x - pts[i - 1].x) < EPS && Math.abs(pts[i].y - pts[i - 1].y) < EPS) continue;
      out.push(pts[i]);
    }
    var keep = [out[0]];
    for (i = 1; i < out.length - 1; i++) {
      var a = keep[keep.length - 1], b = out[i], c = out[i + 1];
      var sameX = Math.abs(a.x - b.x) < EPS && Math.abs(b.x - c.x) < EPS;
      var sameY = Math.abs(a.y - b.y) < EPS && Math.abs(b.y - c.y) < EPS;
      if (sameX || sameY) continue;
      keep.push(b);
    }
    if (out.length > 1) keep.push(out[out.length - 1]);
    return keep;
  }

  function pointOnSeg(px, py, s) {
    if (isHoriz(s)) {
      if (Math.abs(py - s.y1) > EPS) return false;
      return px >= Math.min(s.x1, s.x2) - EPS && px <= Math.max(s.x1, s.x2) + EPS;
    }
    if (Math.abs(px - s.x1) > EPS) return false;
    return py >= Math.min(s.y1, s.y2) - EPS && py <= Math.max(s.y1, s.y2) + EPS;
  }

  function segLen(s) { return Math.abs(s.x2 - s.x1) + Math.abs(s.y2 - s.y1); }

  /* 不同网络的任何接触（共线重叠 / 十字相交 / 端点相接）都算冲突：在 EDA 里都等于并网 */
  function segsConflict(p, q) {
    var ph = isHoriz(p), qh = isHoriz(q);
    if (ph && qh) {
      if (Math.abs(p.y1 - q.y1) > EPS) return null;
      var lo1 = Math.min(p.x1, p.x2), hi1 = Math.max(p.x1, p.x2);
      var lo2 = Math.min(q.x1, q.x2), hi2 = Math.max(q.x1, q.x2);
      if (Math.min(hi1, hi2) - Math.max(lo1, lo2) >= -EPS) return 'collinear';
      return null;
    }
    if (!ph && !qh) {
      if (Math.abs(p.x1 - q.x1) > EPS) return null;
      var la = Math.min(p.y1, p.y2), ha = Math.max(p.y1, p.y2);
      var lb = Math.min(q.y1, q.y2), hb = Math.max(q.y1, q.y2);
      if (Math.min(ha, hb) - Math.max(la, lb) >= -EPS) return 'collinear';
      return null;
    }
    var h = ph ? p : q, v = ph ? q : p;
    var y = h.y1, x = v.x1;
    if (x >= Math.min(h.x1, h.x2) - EPS && x <= Math.max(h.x1, h.x2) + EPS &&
        y >= Math.min(v.y1, v.y2) - EPS && y <= Math.max(v.y1, v.y2) + EPS) return 'cross';
    return null;
  }

  /* ---------------------------------------------------------------- 引脚朝向 */

  function pinSides(pins) {
    var byDes = {}, sides = {}, bodies = [];
    Object.keys(pins).forEach(function (ref) {
      var d = ref.split('.')[0];
      (byDes[d] = byDes[d] || []).push(ref);
    });

    Object.keys(byDes).forEach(function (d) {
      var list = byDes[d];
      var bb = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity };
      for (var i = 0; i < list.length; i++) {
        var p = pins[list[i]];
        bb.minX = Math.min(bb.minX, p.x); bb.maxX = Math.max(bb.maxX, p.x);
        bb.minY = Math.min(bb.minY, p.y); bb.maxY = Math.max(bb.maxY, p.y);
      }
      var w = bb.maxX - bb.minX, h = bb.maxY - bb.minY;
      // 两脚电阻/电容的引脚包围盒退化成一条线，当本体等于没本体，
      // 导线会从两个脚中间穿过去（看着像穿过符号）。按半格补厚把它挡住。
      var padY = (h < EPS) ? 5 : 0, padX = (w < EPS) ? 5 : 0;
      bodies.push({
        des: d,
        minX: bb.minX - padX, maxX: bb.maxX + padX,
        minY: bb.minY - padY, maxY: bb.maxY + padY,
        w: w + 2 * padX, h: h + 2 * padY
      });
      for (var m = 0; m < list.length; m++) {
        var q = pins[list[m]], side;
        if (w > EPS && h > EPS) {
          var dl = Math.abs(q.x - bb.minX), dr = Math.abs(q.x - bb.maxX);
          var dt = Math.abs(q.y - bb.minY), db = Math.abs(q.y - bb.maxY);
          if (dl < EPS) side = 'L';
          else if (dr < EPS) side = 'R';
          else if (dt < EPS) side = 'T';
          else if (db < EPS) side = 'B';
          else side = (dl <= dr && dl <= dt && dl <= db) ? 'L'
            : (dr <= dt && dr <= db) ? 'R'
            : (dt <= db) ? 'T' : 'B';
        } else if (w > EPS) {
          side = (Math.abs(q.x - bb.minX) < EPS) ? 'L' : 'R';
        } else if (h > EPS) {
          side = (Math.abs(q.y - bb.minY) < EPS) ? 'T' : 'B';
        } else {
          side = 'L';
        }
        sides[list[m]] = side;
      }
    });
    return { sides: sides, bodies: bodies };
  }

  function outward(side, d) {
    if (side === 'L') return { x: -d, y: 0 };
    if (side === 'R') return { x: d, y: 0 };
    if (side === 'T') return { x: 0, y: -d };
    return { x: 0, y: d };
  }

  /* ---------------------------------------------------------------- 路由主流程 */

  function route(opts) {
    var pins = opts.pins || {};
    var wires = opts.wires || [];
    var O = opts.options || {};
    var pitch = O.pitch || 10;
    var bendCost = O.bendCost == null ? 12 : O.bendCost;
    var crowdCost = O.crowdCost == null ? 8 : O.crowdCost;
    var farChannels = O.farChannels || 6;
    var maxCand = O.maxCand || 4000;

    var problems = [], routes = [], netUnits = {};

    // 1) 同名网络合并：多段拼网必须先并成一个引脚集合，才能长出汇流干线
    var netPins = {}, netSeq = [], pinNet = {};
    var keepPair = O.keepPairWires === true;
    for (var i = 0; i < wires.length; i++) {
      var w = wires[i];
      if (!w || !w.pins || w.pins.length < 2) continue;
      var net = String(w.net);
      // keepPairWires：同名网络的多段线各自成一条（电源/地靠符号并网，不靠连线）
      var unitId = keepPair ? net + '#' + i : net;
      if (!netPins[unitId]) { netPins[unitId] = []; netSeq.push(unitId); }
      netUnits[unitId] = net;
      for (var j = 0; j < w.pins.length; j++) {
        var ref = w.pins[j];
        if (!pins[ref]) { problems.push('引脚 ' + ref + ' 没有坐标（网络 ' + net + '）'); continue; }
        if (netPins[unitId].indexOf(ref) < 0) netPins[unitId].push(ref);
        pinNet[ref] = net;
      }
    }

    var cls = {};
    netSeq.forEach(function (u) { cls[u] = netClass(netUnits[u] || u); });

    var ps = pinSides(pins);
    var sides = ps.sides, bodies = ps.bodies;

    var bbox = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity };
    Object.keys(pins).forEach(function (ref) {
      var p = pins[ref];
      bbox.minX = Math.min(bbox.minX, p.x); bbox.maxX = Math.max(bbox.maxX, p.x);
      bbox.minY = Math.min(bbox.minY, p.y); bbox.maxY = Math.max(bbox.maxY, p.y);
    });

    // 2) 行/列索引：正交布线只需查"同一行"和"同一列"，不必逐段全扫
    var pinRow = {}, pinCol = {}, resRow = {}, resCol = {};
    function push2(map, key, val) { (map[key] = map[key] || []).push(val); }

    Object.keys(pins).forEach(function (ref) {
      var p = pins[ref];
      push2(pinRow, kk(p.y), { x: p.x, y: p.y, ref: ref, net: pinNet[ref] });
      push2(pinCol, kk(p.x), { x: p.x, y: p.y, ref: ref, net: pinNet[ref] });
    });

    // 每个引脚外侧半格是它的"门口"：只准本网络的线经过或停靠。
    // 不预留的话，先布的电源线会横穿别人门口，后布的地线就再也出不来。
    var esc = pitch * 0.5;
    Object.keys(pins).forEach(function (ref) {
      var o = outward(sides[ref] || 'L', esc);
      var pt = { x: r2(pins[ref].x + o.x), y: r2(pins[ref].y + o.y), ref: ref, net: pinNet[ref] };
      push2(resRow, kk(pt.y), pt);
      push2(resCol, kk(pt.x), pt);
    });

    var placedH = {}, placedV = {};
    function commit(net, seg) {
      if (isHoriz(seg)) push2(placedH, kk(seg.y1), { net: net, seg: seg });
      else push2(placedV, kk(seg.x1), { net: net, seg: seg });
    }
    // 调用方已经画好的图元（例如电源符号前的短线）先登记成占用，后续走线必须绕开
    (O.reserved || []).forEach(function (r) {
      var segs = segments(r.line || []);
      for (var i = 0; i < segs.length; i++) commit(r.net, segs[i]);
    });

    function keysBetween(map, lo, hi) {
      var out = [];
      for (var k in map) {
        var v = Number(k);
        if (v >= lo - EPS && v <= hi + EPS) out.push(k);
      }
      return out;
    }

    /* 单段合法性；命中即淘汰。返回 null 表示可走 */
    function segProblem(seg, net, allowPins) {
      var hor = isHoriz(seg);
      var lo = hor ? Math.min(seg.x1, seg.x2) : Math.min(seg.y1, seg.y2);
      var hi = hor ? Math.max(seg.x1, seg.x2) : Math.max(seg.y1, seg.y2);
      var line = hor ? kk(seg.y1) : kk(seg.x1);

      // 压到别人的引脚 = 静默并网，最严重
      var hits = hor ? (pinRow[line] || []) : (pinCol[line] || []);
      for (var i = 0; i < hits.length; i++) {
        var p = hits[i];
        var t = hor ? p.x : p.y;
        if (t < lo - EPS || t > hi + EPS) continue;
        if (allowPins && allowPins.indexOf(p.ref) >= 0) continue;
        if (p.net === net) continue;                // 同网络压到自己的脚 = 合法 T 接点
        return '压在引脚 ' + p.ref + '（属于 ' + p.net + '）上';
      }

      // 踩到别人引脚的门口
      var res = hor ? (resRow[line] || []) : (resCol[line] || []);
      for (var r = 0; r < res.length; r++) {
        var v = res[r];
        var t2 = hor ? v.x : v.y;
        if (t2 < lo - EPS || t2 > hi + EPS) continue;
        if (v.net === net) continue;
        return '占住引脚 ' + v.ref + ' 的出口（属于 ' + v.net + '）';
      }

      // 穿过别的器件本体
      for (var b = 0; b < bodies.length; b++) {
        var bo = bodies[b];
        if (bo.w < EPS || bo.h < EPS) continue;
        if (hor) {
          if (seg.y1 > bo.minY + EPS && seg.y1 < bo.maxY - EPS &&
              lo < bo.maxX - EPS && hi > bo.minX + EPS) return '横穿器件 ' + bo.des + ' 本体';
        } else {
          if (seg.x1 > bo.minX + EPS && seg.x1 < bo.maxX - EPS &&
              lo < bo.maxY - EPS && hi > bo.minY + EPS) return '纵穿器件 ' + bo.des + ' 本体';
        }
      }

      // 撞上已有导线（不同网络）
      var sameLine = hor ? (placedH[line] || []) : (placedV[line] || []);
      for (var s = 0; s < sameLine.length; s++) {
        if (sameLine[s].net === net) continue;
        var kind = segsConflict(seg, sameLine[s].seg);
        if (kind) return '与网络 ' + sameLine[s].net + ' 的导线' + (kind === 'cross' ? '交叉' : '重叠');
      }
      var crossKeys = keysBetween(hor ? placedV : placedH, lo, hi);
      for (var c = 0; c < crossKeys.length; c++) {
        var list = hor ? (placedV[crossKeys[c]] || []) : (placedH[crossKeys[c]] || []);
        for (var q = 0; q < list.length; q++) {
          if (list[q].net === net) continue;
          var kind2 = segsConflict(seg, list[q].seg);
          if (kind2) return '与网络 ' + list[q].net + ' 的导线' + (kind2 === 'cross' ? '交叉' : '重叠');
        }
      }
      return null;
    }

    function crowd(seg) {
      var hor = isHoriz(seg), c = 0;
      var lo = hor ? Math.min(seg.x1, seg.x2) : Math.min(seg.y1, seg.y2);
      var hi = hor ? Math.max(seg.x1, seg.x2) : Math.max(seg.y1, seg.y2);
      // 平行且只隔一格：读起来像一根粗线，加代价把它推开
      var neigh = hor ? (placedH[kk(seg.y1 + pitch)] || []).concat(placedH[kk(seg.y1 - pitch)] || [])
        : (placedV[kk(seg.x1 + pitch)] || []).concat(placedV[kk(seg.x1 - pitch)] || []);
      for (var i = 0; i < neigh.length; i++) {
        var s2 = neigh[i].seg;
        var lo2 = hor ? Math.min(s2.x1, s2.x2) : Math.min(s2.y1, s2.y2);
        var hi2 = hor ? Math.max(s2.x1, s2.x2) : Math.max(s2.y1, s2.y2);
        if (Math.min(hi, hi2) - Math.max(lo, lo2) > 0) c += crowdCost;
      }
      return c;
    }

    function segsOf(pts) { return segments(ptsToLine(pts)); }

    function scoreOf(pts) {
      var segs = segsOf(pts), total = 0;
      for (var i = 0; i < segs.length; i++) total += segLen(segs[i]) + crowd(segs[i]);
      total += (segs.length - 1) * bendCost;
      return total;
    }

    function validOf(pts, net, allowPins) {
      var segs = segsOf(pts);
      for (var i = 0; i < segs.length; i++) {
        var pr = segProblem(segs[i], net, allowPins);
        if (pr) return pr;
      }
      return null;
    }

    /* 引脚只能被走一次：两端各有一个半格逃逸段，折返回来的话，线会原路压回引脚口，
       看着像穿过引脚，也容易和邻脚打架。这里只禁"回头踩同一个脚"，不限制左右走位。 */
    function noBacktrack(pts, refA, refB) {
      var a = pins[refA], b = pins[refB], na = 0, nb = 0;
      for (var i = 0; i < pts.length; i++) {
        if (Math.abs(pts[i].x - a.x) < EPS && Math.abs(pts[i].y - a.y) < EPS) na++;
        if (Math.abs(pts[i].x - b.x) < EPS && Math.abs(pts[i].y - b.y) < EPS) nb++;
      }
      if (na > 1) return '线在起点引脚上折返（会压住自己的脚）';
      if (nb > 1) return '线在终点引脚上折返（会压住自己的脚）';
      return null;
    }

    function uniqNums(list) {
      var seen = {}, out = [];
      for (var i = 0; i < list.length; i++) {
        var v = r2(list[i]);
        if (seen[v]) continue;
        seen[v] = true;
        out.push(v);
      }
      return out;
    }

    function channelsNear(v, span) {
      var out = [];
      for (var k = 1; k <= span; k++) out.push(v - k * pitch, v + k * pitch);
      return uniqNums(out);
    }

    function outerChannels(min, max) {
      var out = [];
      for (var k = 1; k <= farChannels; k++) out.push(min - k * pitch, max + k * pitch);
      return uniqNums(out);
    }

    /* 从逃逸点 e 到落点 f 的候选路径（e、f 都已在引脚外侧半格） */
    function candidates(e, f) {
      var out = [];
      var vNear = channelsNear(e.x, 4).concat(channelsNear(f.x, 4));
      var hNear = channelsNear(e.y, 4).concat(channelsNear(f.y, 4));
      var vOut = outerChannels(bbox.minX, bbox.maxX);
      var hOut = outerChannels(bbox.minY, bbox.maxY);
      var i;

      // 直线：已对齐时直接连，零拐点
      if (Math.abs(e.x - f.x) < EPS || Math.abs(e.y - f.y) < EPS) out.push([e, f]);

      // L 形两种
      out.push([e, { x: f.x, y: e.y }, f]);
      out.push([e, { x: e.x, y: f.y }, f]);

      // Z 形：一次竖向换道 / 一次横向换道
      for (i = 0; i < vNear.length; i++) out.push([e, { x: vNear[i], y: e.y }, { x: vNear[i], y: f.y }, f]);
      for (i = 0; i < hNear.length; i++) out.push([e, { x: e.x, y: hNear[i] }, { x: f.x, y: hNear[i] }, f]);
      for (i = 0; i < vOut.length; i++) out.push([e, { x: vOut[i], y: e.y }, { x: vOut[i], y: f.y }, f]);
      for (i = 0; i < hOut.length; i++) out.push([e, { x: e.x, y: hOut[i] }, { x: f.x, y: hOut[i] }, f]);

      // 双 Z：先在自己门口附近换道，横移到另一侧通道，再折向目标。
      // 门口被邻脚挡住时，单 Z 全废，只有这个形状走得通。
      var vA = channelsNear(e.x, 3), vB = channelsNear(f.x, 3);
      var hM = uniqNums(channelsNear(e.y, 2).concat(channelsNear(f.y, 2)).concat(hNear));
      var a, b, m;
      for (a = 0; a < vA.length; a++) {
        for (b = 0; b < vB.length; b++) {
          for (m = 0; m < hM.length; m++) {
            out.push([e, { x: vA[a], y: e.y }, { x: vA[a], y: hM[m] },
              { x: vB[b], y: hM[m] }, { x: vB[b], y: f.y }, f]);
          }
        }
      }
      // 外圈双 Z：绕到器件外再回来，跨整颗芯片时用
      for (a = 0; a < vOut.length; a++) {
        for (m = 0; m < hOut.length; m++) {
          out.push([e, { x: e.x, y: hOut[m] }, { x: vOut[a], y: hOut[m] }, { x: vOut[a], y: f.y }, f]);
          out.push([e, { x: vOut[a], y: e.y }, { x: vOut[a], y: hOut[m] }, { x: f.x, y: hOut[m] }, f]);
        }
      }
      return out;
    }

    /* 接一对引脚：先试直连，再试带逃逸的换道形状。
       直连优先是有讲究的：两个脚本来就对齐时，任何"先出去一格再拐回来"都是没必要的台阶。 */
    function connect(fromRef, toRef, net) {
      var a = pins[fromRef], b = pins[toRef];
      var sideA = sides[fromRef] || 'L', sideB = sides[toRef] || 'L';
      var oa = outward(sideA, esc), ob = outward(sideB, esc);
      var e = { x: r2(a.x + oa.x), y: r2(a.y + oa.y) };
      var f = { x: r2(b.x + ob.x), y: r2(b.y + ob.y) };

      var cands = [];
      // ① 直连：同一个 x 或同一个 y，一根线到底
      if (Math.abs(a.x - b.x) < EPS || Math.abs(a.y - b.y) < EPS) cands.push([a, b]);
      // ② 一个拐点直接到脚
      cands.push([a, { x: b.x, y: a.y }, b]);
      cands.push([a, { x: a.x, y: b.y }, b]);
      // ③ 带逃逸的换道形状（门口被邻脚挡住时才用得上）
      var mids = candidates(e, f);
      for (var mi = 0; mi < mids.length; mi++) {
        cands.push([a].concat(mids[mi]).concat([b]));
      }

      var best = null, bestScore = Infinity, bestWhy = null, tried = 0, whyCount = {};

      for (var i = 0; i < cands.length && tried < maxCand; i++) {
        var pts = compactPts(cands[i]);
        tried++;
        var why = noBacktrack(pts, fromRef, toRef) || validOf(pts, net, [fromRef, toRef]);
        if (why) {
          if (!bestWhy) bestWhy = why;
          var tag = String(why).replace(/（.*$/, '').replace(/引脚 \S+/, '引脚#').replace(/器件 \S+/, '器件#');
          whyCount[tag] = (whyCount[tag] || 0) + 1;
          continue;
        }
        var s1 = scoreOf(pts);
        if (s1 < bestScore) { bestScore = s1; best = pts; }
      }

      if (!best) {
        var top = Object.keys(whyCount).sort(function (x, y) { return whyCount[y] - whyCount[x]; }).slice(0, 3);
        var brief = top.map(function (t) { return t + '×' + whyCount[t]; }).join('，');
        return { error: (bestWhy || '无可用通道') + (brief ? '（各类被拒：' + brief + '）' : '') };
      }
      return { pts: best, score: bestScore, tried: tried };
    }

    // 3) 顺序：短信号先铺，再电源，最后地。
    //    地放最后是有意的：地可以借最外圈任一通道，自由度最大；先铺地反而会把去耦的出口堵死。
    var order = netSeq.slice().sort(function (x, y) {
      var pr = O.netOrder === 'power-first'
        ? { ground: 0, supply: 1, signal: 2 }
        : { signal: 0, supply: 1, ground: 2 };
      if (pr[cls[x]] !== pr[cls[y]]) return pr[cls[x]] - pr[cls[y]];
      return netPins[x].length - netPins[y].length;
    });

    for (var ni = 0; ni < order.length; ni++) {
      var unit = order[ni];
      var net = netUnits[unit] || unit;
      var plist = netPins[unit].slice().sort(function (x, y) {
        var pa = pins[x], pb = pins[y];
        return (pa.x - pb.x) || (pa.y - pb.y);
      });
      if (!plist.length) continue;

      var done = [plist[0]];
      var pending = plist.slice(1);
      while (pending.length) {
        // 每次都接"离已连集合最近"的那个脚：短支路先成，长支路最后走，通道留得住
        var bestIdx = 0, bestD = Infinity, bestTo = null;
        for (var q = 0; q < pending.length; q++) {
          for (var t = 0; t < done.length; t++) {
            var pa2 = pins[pending[q]], pb2 = pins[done[t]];
            var d = Math.abs(pa2.x - pb2.x) + Math.abs(pa2.y - pb2.y);
            if (d < bestD) { bestD = d; bestIdx = q; bestTo = done[t]; }
          }
        }
        var fromRef = pending[bestIdx];
        var res = connect(bestTo, fromRef, net);
        pending.splice(bestIdx, 1);
        if (res.error) {
          problems.push('网络 ' + net + ' 的引脚 ' + fromRef + ' 接不到干线（' + res.error + '）');
          done.push(fromRef);
          continue;
        }
        var line = ptsToLine(res.pts);
        var segs = segments(line);
        for (var s2 = 0; s2 < segs.length; s2++) commit(net, segs[s2]);
        routes.push({ net: net, cls: cls[net], from: fromRef, to: bestTo, line: line, score: res.score });
        done.push(fromRef);
      }
    }

    var violations = check(routes, pins, pinNet);
    var stats = {
      nets: order.length,
      routed: routes.length,
      totalLength: routes.reduce(function (acc, rt) {
        return acc + segments(rt.line).reduce(function (a2, s) { return a2 + segLen(s); }, 0);
      }, 0),
      bends: routes.reduce(function (acc, rt) { return acc + (rt.line.length / 2 - 2); }, 0),
      violations: violations.length
    };

    return { routes: routes, stats: stats, violations: violations, problems: problems };
  }

  /* 自检：不同网络之间不得重叠、不得交叉、不得压到别人的引脚（独立于布线过程再验一遍） */
  function check(routes, pins, pinNet) {
    var bad = [];
    for (var i = 0; i < routes.length; i++) {
      for (var j = i + 1; j < routes.length; j++) {
        if (routes[i].net === routes[j].net) continue;
        var A = segments(routes[i].line), B = segments(routes[j].line);
        for (var a = 0; a < A.length; a++) {
          for (var b = 0; b < B.length; b++) {
            var kind = segsConflict(A[a], B[b]);
            if (kind) {
              bad.push('网络 ' + routes[i].net + ' 与 ' + routes[j].net +
                (kind === 'cross' ? ' 交叉' : ' 重叠'));
            }
          }
        }
      }
    }

    var refs = Object.keys(pins);
    for (var n = 0; n < routes.length; n++) {
      var segs = segments(routes[n].line);
      var own = routes[n].net;
      for (var s = 0; s < segs.length; s++) {
        for (var r = 0; r < refs.length; r++) {
          var ref = refs[r];
          var p = pins[ref];
          if (!pointOnSeg(p.x, p.y, segs[s])) continue;
          if ((pinNet && pinNet[ref]) === own) continue;
          bad.push('网络 ' + own + ' 的导线压过引脚 ' + ref +
            '（该脚属于 ' + (pinNet ? pinNet[ref] : '?') + '，会静默并网）');
        }
      }
    }

    var uniqBad = [], seen = {};
    for (var d = 0; d < bad.length; d++) {
      if (seen[bad[d]]) continue;
      seen[bad[d]] = true;
      uniqBad.push(bad[d]);
    }
    return uniqBad;
  }

  return {
    route: route,
    check: check,
    netClass: netClass,
    segments: segments,
    compact: compactPts,
    pinSides: pinSides
  };
});
