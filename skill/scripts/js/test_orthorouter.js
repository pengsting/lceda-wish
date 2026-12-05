/* 路由器离线测试：不需要开 EDA，也不需要开工程。
 *
 * 用法: node test_orthorouter.js
 * 两个场景：
 *   1. 贴脚去耦（电源靠符号并网，每条支路各自独立 → keepPairWires）
 *   2. 三脚信号网（同名网络必须并成一条干线，走 T 接）
 * 每个场景判据：正交 / 两端落在声明的引脚上 / 零交叉零重叠零压脚 / 每个脚都连上
 */
'use strict';

var ORTHO = require('./orthorouter.js');
var fails = [];

function ortho(line, tag) {
  for (var i = 0; i + 3 < line.length; i += 2) {
    if (Math.abs(line[i] - line[i + 2]) > 0.011 && Math.abs(line[i + 1] - line[i + 3]) > 0.011) {
      fails.push(tag + ' 有斜线段: (' + line[i] + ',' + line[i + 1] + ') -> (' +
        line[i + 2] + ',' + line[i + 3] + ')');
    }
  }
}

function endpoints(res, pins, tag) {
  res.routes.forEach(function (r) {
    var a = pins[r.from], b = pins[r.to];
    if (!a || !b) { fails.push(tag + ' 路由两端缺坐标: ' + r.from + ' / ' + r.to); return; }
    var p0 = { x: r.line[0], y: r.line[1] };
    var p1 = { x: r.line[r.line.length - 2], y: r.line[r.line.length - 1] };
    var ok = (Math.abs(p0.x - a.x) < 0.011 && Math.abs(p0.y - a.y) < 0.011 &&
              Math.abs(p1.x - b.x) < 0.011 && Math.abs(p1.y - b.y) < 0.011) ||
             (Math.abs(p0.x - b.x) < 0.011 && Math.abs(p0.y - b.y) < 0.011 &&
              Math.abs(p1.x - a.x) < 0.011 && Math.abs(p1.y - a.y) < 0.011);
    if (!ok) {
      fails.push(tag + ' 线没落在 ' + r.from + ' 与 ' + r.to + ' 上: (' + p0.x + ',' + p0.y +
        ') -> (' + p1.x + ',' + p1.y + ')');
    }
  });
}

function connected(res, pins, wires, tag) {
  var netOf = {};
  wires.forEach(function (w) {
    w.pins.forEach(function (p) { netOf[p] = String(w.net); });
  });
  Object.keys(netOf).forEach(function (ref) {
    var p = pins[ref];
    var hit = false;
    res.routes.forEach(function (r) {
      if (String(r.net) !== netOf[ref]) return;
      var l = r.line;
      for (var i = 0; i + 3 < l.length && !hit; i += 2) {
        var hor = Math.abs(l[i + 1] - l[i + 3]) < 0.011;
        if (hor) {
          hit = Math.abs(p.y - l[i + 1]) < 0.011 && p.x >= Math.min(l[i], l[i + 2]) - 0.011 &&
                p.x <= Math.max(l[i], l[i + 2]) + 0.011;
        } else {
          hit = Math.abs(p.x - l[i]) < 0.011 && p.y >= Math.min(l[i + 1], l[i + 3]) - 0.011 &&
                p.y <= Math.max(l[i + 1], l[i + 3]) + 0.011;
        }
      }
    });
    if (!hit) fails.push(tag + ' 引脚 ' + ref + ' 没被连上');
  });
}

function summarize(name, res, ms) {
  var st = res.stats;
  console.log(name + ': 支路 ' + st.routed + ' / 总长 ' + st.totalLength +
    ' / 拐点 ' + st.bends + ' / 违规 ' + res.violations.length + ' / ' + ms + ' ms');
  if (res.problems.length) fails = fails.concat(res.problems);
  if (res.violations.length) fails = fails.concat(res.violations);
}

/* ---------------- 场景 1：64 脚 MCU + 贴脚去耦（电源走符号，支路独立） ------- */
function sceneDecoup() {
  var pins = {}, i;
  for (i = 0; i < 16; i++) {
    pins['U1.' + (i + 1)] = { x: 500, y: 200 + i * 10 };      // 左边 1..16
    pins['U1.' + (i + 17)] = { x: 500 + i * 10, y: 160 };     // 上面 17..32
    pins['U1.' + (i + 33)] = { x: 660, y: 200 + i * 10 };     // 右边 33..48
    pins['U1.' + (i + 49)] = { x: 500 + i * 10, y: 390 };     // 下面 49..64
  }
  // 去耦电容贴着对应电源脚：靠芯片的那个脚距脚 20
  pins['C1.1'] = { x: 440, y: 200 }; pins['C1.2'] = { x: 480, y: 200 };
  pins['C2.1'] = { x: 440, y: 230 }; pins['C2.2'] = { x: 480, y: 230 };
  pins['C3.1'] = { x: 680, y: 200 }; pins['C3.2'] = { x: 720, y: 200 };
  // BOOT0 下拉
  pins['R1.1'] = { x: 540, y: 440 }; pins['R1.2'] = { x: 580, y: 440 };

  var wires = [
    { pins: ['C1.2', 'U1.3'], net: '+3V3' },
    { pins: ['C2.2', 'U1.5'], net: '+3V3' },
    { pins: ['C3.2', 'U1.36'], net: '+3V3' },
    { pins: ['R1.2', 'U1.58'], net: 'BOOT0' }
  ];

  var t0 = Date.now();
  var res = ORTHO.route({
    pins: pins, wires: wires,
    options: { pitch: 10, keepPairWires: true, reserved: [] }
  });
  var ms = Date.now() - t0;

  summarize('场景1 贴脚去耦', res, ms);
  res.routes.forEach(function (r) { ortho(r.line, '场景1'); });
  endpoints(res, pins, '场景1');
  connected(res, pins, wires, '场景1');
  return res;
}

/* ---------------- 场景 2：同一信号网 3 个脚，必须并成一条干线 -------------- */
function sceneBus() {
  var pins = {
    'U1.1': { x: 500, y: 210 }, 'U1.2': { x: 500, y: 230 }, 'U1.3': { x: 500, y: 250 },
    'U1.4': { x: 660, y: 210 }, 'U1.5': { x: 660, y: 230 },
    'R1.1': { x: 420, y: 300 }, 'R1.2': { x: 460, y: 300 },
    'R2.1': { x: 420, y: 330 }, 'R2.2': { x: 460, y: 330 }
  };
  var wires = [
    { pins: ['R1.2', 'U1.1'], net: 'I2C_SDA' },
    { pins: ['R2.2', 'U1.2'], net: 'I2C_SDA' },
    { pins: ['U1.4', 'U1.5'], net: 'I2C_SCL' }
  ];

  var t0 = Date.now();
  var res = ORTHO.route({ pins: pins, wires: wires, options: { pitch: 10 } });
  var ms = Date.now() - t0;

  summarize('场景2 三脚信号网', res, ms);
  res.routes.forEach(function (r) { ortho(r.line, '场景2'); });
  endpoints(res, pins, '场景2');
  connected(res, pins, wires, '场景2');
  return res;
}

sceneDecoup();
sceneBus();

if (fails.length) {
  console.log('\n判定: FAIL');
  fails.slice(0, 30).forEach(function (f) { console.log('  - ' + f); });
  if (fails.length > 30) console.log('  ... 共 ' + fails.length + ' 条');
  process.exit(1);
}
console.log('\n判定: PASS');
process.exit(0);
