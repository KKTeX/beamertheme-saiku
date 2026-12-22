-- saiku-craft.lua — 細工の文様を PDF の図形として書き出す（look=kiriko・raden の土台）
--
-- Copyright (c) 2026 Kosei Kawaguchi (a.k.a. KKTeX)
-- Released under the MIT License (see LICENSE.md)
-- saiku v0.1.0 (2026-12-18)
--
-- 画像は使わない。文様は凸多角形の並びで、面ごとに色を計算して塗る。
-- 座標は saiku の単位（用紙幅 960）。原点は絵の左上、y は下へ正。
--   C        多角形の塗り・切り抜き・縁の内寄せ、文様の1単位（C.unit）と敷き詰め（C.tile）
--   C.kiriko 切子。V 字に削った面を、面の向きと光の向き（light）から塗り分ける
--   C.raden  螺鈿。貝の片を、場所でゆるやかに変わる色（turn で全体がずれる）で塗る
saiku = saiku or {}
local C = {}
local K = 160/960/25.4*72          -- 1 単位（bp）。C.unit_sp で用紙に合わせる
function C.setunit(sp) K = sp/65536/72.27*72 end
local fmt, sin, cos, pi, sqrt = string.format, math.sin, math.cos, math.pi, math.sqrt
local floor, abs, max, min, atan = math.floor, math.abs, math.max, math.min, math.atan
local buf = {}

------------------------------------------------------------------ 出力
local function n(v) return (fmt("%.2f", v):gsub("%.?0+$", "")) end
local function XY(x, y) return n(x*K).." "..n(-y*K) end
local function put(s) buf[#buf+1] = s end
local function col(c) return fmt("%.3f %.3f %.3f", c[1], c[2], c[3]) end
C.put, C.XY, C.col = put, XY, col
function C.path(p)
  local t = {XY(p[1][1], p[1][2]).." m"}
  for i = 2, #p do t[#t+1] = XY(p[i][1], p[i][2]).." l" end
  return table.concat(t, " ").." h"
end
-- 塗り。seam を渡すと、隣り合う面の継ぎ目が透けないように同じ色で細く縁を引く
function C.fill(p, c, seam)
  if seam then put(fmt("%s rg %s RG %s w 1 j %s B", col(c), col(c), n(seam*K), C.path(p)))
  else put(col(c).." rg "..C.path(p).." f") end
end
function C.line(p, c, w, open)
  local t = {XY(p[1][1], p[1][2]).." m"}
  for i = 2, #p do t[#t+1] = XY(p[i][1], p[i][2]).." l" end
  put(fmt("%s RG %s w 1 J 1 j %s %s", col(c), n(w*K), table.concat(t, " "), open and "S" or "s"))
end
function C.clip(p) put("q "..C.path(p).." W n") end
function C.restore() put("Q") end
function C.take() local s = "q "..table.concat(buf, "\n").." Q"; buf = {}; return s end
function C.flush()                                    -- 今の位置を原点にして、TeX の行に置く
  local w = node.new("whatsit", "pdf_literal")
  w.mode, w.data = 0, C.take()
  node.write(w)
end

------------------------------------------------------------------ 色と乱数
function C.hex(s) return {tonumber(s:sub(1,2),16)/255, tonumber(s:sub(3,4),16)/255, tonumber(s:sub(5,6),16)/255} end
local function mix(a, b, t) t = max(0, min(1, t)); return {a[1]+(b[1]-a[1])*t, a[2]+(b[2]-a[2])*t, a[3]+(b[3]-a[3])*t} end
C.mix = mix
function C.ramp(stops, t)            -- stops = {{0,色},{.5,色},{1,色}}
  t = max(0, min(1, t))
  for i = 2, #stops do
    if t <= stops[i][1] then
      return mix(stops[i-1][2], stops[i][2], (t-stops[i-1][1])/(stops[i][1]-stops[i-1][1]))
    end
  end
  return stops[#stops][2]
end
local seed = 1
function C.seed(s) seed = s end
local function rnd() seed = (seed*16807) % 2147483647; return seed/2147483647 end
C.rnd = rnd
-- 座標から決まる値のノイズ（なめらか）
local function h2(i, j) local v = sin(i*127.1+j*311.7)*43758.5453; return v-floor(v) end
C.hash = h2
function C.noise(x, y)
  local i, j = floor(x), floor(y); local u, v = x-i, y-j
  u, v = u*u*(3-2*u), v*v*(3-2*v)
  return (h2(i,j)*(1-u)+h2(i+1,j)*u)*(1-v)+(h2(i,j+1)*(1-u)+h2(i+1,j+1)*u)*v
end

------------------------------------------------------------------ 図形
function C.center(p) local x, y = 0, 0; for _, q in ipairs(p) do x, y = x+q[1], y+q[2] end; return x/#p, y/#p end
local function area(p) local s = 0; for i = 1, #p do local a, b = p[i], p[i%#p+1]; s = s+a[1]*b[2]-b[1]*a[2] end; return s/2 end
C.area = area
function C.regular(cx, cy, r, k, a0) local p = {}; for i = 0, k-1 do local a = a0+2*pi*i/k; p[#p+1] = {cx+r*cos(a), cy+r*sin(a)} end; return p end
-- 凸多角形を各辺から w だけ内側へ。つぶれるときは nil
function C.inset(p, w)
  local s = area(p) > 0 and 1 or -1
  local L = {}
  for i = 1, #p do
    local a, b = p[i], p[i%#p+1]; local dx, dy = b[1]-a[1], b[2]-a[2]; local l = sqrt(dx*dx+dy*dy)
    if l < 1e-6 then return nil end
    local nx, ny = -dy/l*s, dx/l*s
    L[i] = {a[1]+nx*w, a[2]+ny*w, dx/l, dy/l}
  end
  local q = {}
  for i = 1, #p do
    local A, B = L[(i-2)%#p+1], L[i]
    local d = A[3]*B[4]-A[4]*B[3]
    if abs(d) < 1e-4 then q[i] = {B[1], B[2]} else
      local t = ((B[1]-A[1])*B[4]-(B[2]-A[2])*B[3])/d
      q[i] = {A[1]+A[3]*t, A[2]+A[4]*t}
    end
  end
  for i = 1, #p do -- 向きが変わった辺があればつぶれている
    local a, b, c, d = p[i], p[i%#p+1], q[i], q[i%#q+1]
    if (b[1]-a[1])*(d[1]-c[1])+(b[2]-a[2])*(d[2]-c[2]) <= 0 then return nil end
  end
  return q
end

-- 凸多角形を直線で切り分ける。cut(tiles, {a, b}) は a-b を通る直線で全部の面を割る
function C.cut(tiles, a, b)
  local out = {}
  local function side(q) return (b[1]-a[1])*(q[2]-a[2])-(b[2]-a[2])*(q[1]-a[1]) end
  for _, p in ipairs(tiles) do
    local L, R = {}, {}
    for i = 1, #p do
      local u, v = p[i], p[i%#p+1]; local su, sv = side(u), side(v)
      if su >= -1e-7 then L[#L+1] = u end
      if su <= 1e-7 then R[#R+1] = u end
      if (su > 1e-7 and sv < -1e-7) or (su < -1e-7 and sv > 1e-7) then
        local t = su/(su-sv); local m = {u[1]+(v[1]-u[1])*t, u[2]+(v[2]-u[2])*t}
        L[#L+1] = m; R[#R+1] = m
      end
    end
    if #L >= 3 and abs(area(L)) > 1e-5 then out[#out+1] = L end
    if #R >= 3 and abs(area(R)) > 1e-5 then out[#out+1] = R end
  end
  return out
end
function C.map(p, f) local q = {}; for i, v in ipairs(p) do local x, y = f(v[1], v[2]); q[i] = {x, y} end; return q end

-- 文様の1単位（凸多角形の並び）。{tiles, 横の周期, 縦の周期, ずらし}
C.unit = {}
do
  local sq = {{0,0},{1,0},{1,1},{0,1}}
  local t = {sq}
  for _, l in ipairs{{{0,0},{1,1}},{{0,1},{1,0}},{{0,0},{1,.5}},{{0,0},{.5,1}},{{1,0},{0,.5}},{{1,0},{.5,1}},
                     {{0,1},{1,.5}},{{0,1},{.5,0}},{{1,1},{0,.5}},{{1,1},{.5,0}}} do t = C.cut(t, l[1], l[2]) end
  C.unit.kiku = {tiles = t, w = 1, h = 1}                      -- 菊つなぎ
  C.unit.nanako = {tiles = {{{.5,0},{1,.5},{.5,1},{0,.5}}, {{1,.5},{1.5,1},{1,1.5},{.5,1}}}, w = 1, h = 1} -- 魚子
  -- 麻の葉: 正三角形を重心で3つに割る
  local s3 = sqrt(3)
  local function tri(a, b, c) local g = {(a[1]+b[1]+c[1])/3, (a[2]+b[2]+c[2])/3}; return {a,b,g}, {b,c,g}, {c,a,g} end
  local as = {}
  local function add(a, b, c) for _, q in ipairs{tri(a, b, c)} do as[#as+1] = q end end
  add({0,0},{1,0},{.5,s3/2}); add({1,0},{1.5,s3/2},{.5,s3/2}); add({.5,s3/2},{1.5,s3/2},{1,s3}); add({.5,s3/2},{1,s3},{0,s3})
  C.unit.asanoha = {tiles = as, w = 1, h = s3}
  -- 六角籠目: 正六角形と正三角形
  local function hexa(x, y) return C.regular(x, y, .5, 6, 0) end
  local function up(x, y) return {{x,y},{x+.5,y},{x+.25,y+s3/4}} end
  local function dn(x, y) return {{x,y},{x+.25,y-s3/4},{x+.5,y}} end
  C.unit.kagome = {tiles = {hexa(0,0), hexa(.5,s3/2), {{.5,0},{.75,s3/4},{.25,s3/4}}, {{.5,0},{.25,-s3/4},{.75,-s3/4}},
     {{1,s3/2},{1.25,3*s3/4},{.75,3*s3/4}}, {{1,s3/2},{.75,s3/4},{1.25,s3/4}}}, w = 1, h = s3}
  C.unit.square = {tiles = {sq}, w = 1, h = 1}                 -- 市松
  C.unit.tri = {tiles = {{{0,0},{1,0},{.5,s3/2}},{{1,0},{1.5,s3/2},{.5,s3/2}},{{.5,s3/2},{1.5,s3/2},{1,s3}},{{.5,s3/2},{1,s3},{0,s3}}}, w = 1, h = s3}
  local r = 1/s3
  C.unit.hexagon = {tiles = {C.regular(0,0,r,6,pi/6), C.regular(.5,1.5*r,r,6,pi/6)}, w = 1, h = 3*r}
end
-- 1単位を x0..x1, y0..y1 に敷く。s は大きさ、f(面, i, j, k) を面ごとに呼ぶ
function C.tile(u, s, x0, y0, x1, y1, f, ox, oy)
  u = C.unit[u]; ox, oy = ox or x0, oy or y0
  for j = floor((y0-oy)/s/u.h)-1, floor((y1-oy)/s/u.h)+1 do
    for i = floor((x0-ox)/s/u.w)-1, floor((x1-ox)/s/u.w)+1 do
      for k, t in ipairs(u.tiles) do
        local p, a, b, c, d = {}, 1e9, 1e9, -1e9, -1e9
        for m, v in ipairs(t) do
          local x, y = ox+(v[1]+i*u.w)*s, oy+(v[2]+j*u.h)*s
          p[m] = {x, y}; a, b, c, d = min(a, x), min(b, y), max(c, x), max(d, y)
        end
        if c > x0 and a < x1 and d > y0 and b < y1 then f(p, i, j, k) end
      end
    end
  end
end

------------------------------------------------------------------ 切子
do
local G = {}
C.kiriko = G
local H, ramp = C.hex, C.ramp
G.light = -2.2                                       -- 光の来る向き（ラジアン、y は下）
-- 色ガラス: deep / top / glow は削っていない面、ramp は削った面の暗い側から光る側
G.glass = {
  ruri   = {deep = H"040A33", top = H"0E2390", glow = H"2D57E0", ramp = {{0,H"050D42"},{.26,H"1536AC"},{.50,H"5F8BEE"},{.74,H"D5E3FF"},{1,H"FFFFFF"}}},
  beni   = {deep = H"3A020B", top = H"970E22", glow = H"DE2C40", ramp = {{0,H"46030F"},{.26,H"B0162D"},{.50,H"EE6E7A"},{.74,H"FFDEDF"},{1,H"FFFFFF"}}},
  midori = {deep = H"02231C", top = H"086049", glow = H"1FA67B", ramp = {{0,H"032C22"},{.26,H"0C7A5B"},{.50,H"5CC3A1"},{.74,H"D6F4E9"},{1,H"FFFFFF"}}},
  kohaku = {deep = H"3F1C02", top = H"A85F06", glow = H"F0A526", ramp = {{0,H"552A03"},{.26,H"C67A0C"},{.50,H"F9BE55"},{.74,H"FFF0CC"},{1,H"FFFFFF"}}},
  murasaki = {deep = H"1B0733", top = H"4E1E8A", glow = H"8A4BD6", ramp = {{0,H"230A44"},{.26,H"5F2BA6"},{.50,H"AC82E6"},{.74,H"EADDFB"},{1,H"FFFFFF"}}},
  suki   = {deep = H"8E9AAC", top = H"D3DBE6", glow = H"EEF2F8", ramp = {{0,H"8796AB"},{.28,H"B4C0D0"},{.52,H"DDE4EE"},{.74,H"F4F7FB"},{1,H"FFFFFF"}}},
  sukikuro = {deep = H"0A1230", top = H"26325C", glow = H"3A4878", ramp = {{0,H"0C1536"},{.28,H"2C3A68"},{.52,H"5A6A9E"},{.74,H"9AA8D2"},{1,H"DCE4FA"}}},
}
-- 名前か、16 進の色（RRGGBB）からガラスを作る。前に付ける語で色を寄せる
--   suki:<色>  透明なガラスに、その色をわずかに映す（棒グラフの相手、箱の縁）
--   kuro:<色>  黒地に置く、くすんだガラス
--   fuka:<色>  明るい面も色を残したガラス（白地に置く字の中身。白い面が地に溶けないように）
function G.get(name)
  if G.glass[name] then return G.glass[name] end
  local kind, of = name:match("^(%a+):(.+)$")
  if kind then
    local b, g = G.get(of), nil
    if kind == "fuka" then
      g = {deep = b.deep, top = b.top, glow = b.glow, ramp = {{0,b.deep},{.35,b.top},{.70,b.glow},{1,mix(b.glow, {1,1,1}, .46)}}}
    else
      local base, t = G.glass[kind == "kuro" and "sukikuro" or "suki"], nil
      local m = (b.top[1]+b.top[2]+b.top[3])/3
      t = mix(b.top, {m,m,m}, kind == "kuro" and .35 or .58)
      local function tone(c)
        local l = (c[1]+c[2]+c[3])/3
        if kind == "kuro" then return mix(mix({0,0,0}, t, min(1, l/m)), {1,1,1}, max(0, l-m)/(1-m)) end
        return mix({1,1,1}, t, (1-l)/(1-m))
      end
      g = {deep = tone(base.deep), top = tone(base.top), glow = tone(base.glow), ramp = {}}
      for i, s in ipairs(base.ramp) do g.ramp[i] = {s[1], tone(s[2])} end
    end
    G.glass[name] = g
    return g
  end
  local c, b, w = H(name:gsub("#", "")), {0,0,0}, {1,1,1}
  local g = {deep = mix(c, b, .72), top = mix(c, b, .22), glow = mix(c, w, .16),
    ramp = {{0, mix(c, b, .66)},{.26, mix(c, b, .08)},{.50, mix(c, w, .45)},{.74, mix(c, w, .84)},{1, w}}}
  G.glass[name] = g
  return g
end
local function shine(a, jitter)                      -- 面の外向きの法線 a から明るさ
  local d = a-G.light
  return max(0, min(1, (.40*(.5+.5*cos(d))+.60*(.5+.5*cos(2*d+.5)))*1.08+(jitter or 0)))
end
-- 面を1つ削る: 縁から w だけ斜めに落とし、真ん中に色を残す（w が大きければ角錐になる）
--   top 残す面の色、j 面ごとの明るさのばらつき、lo 明るさの下限（細かい文様で溝をそろえて見せる）
function G.bevel(p, w, g, top, j, lo)
  local s = C.area(p) > 0 and 1 or -1
  lo = lo or 0
  local q, wx, wy = C.inset(p, w)
  if not q then wx, wy = C.center(p) end
  for i = 1, #p do
    local a, b = p[i], p[i%#p+1]
    local ang = atan(-(b[1]-a[1])*s, (b[2]-a[2])*s)
    local c = ramp(g.ramp, lo+(1-lo)*shine(ang, (C.hash((a[1]+b[1])*.37, (a[2]+b[2])*.61)-.5)*(j or .34)))
    if q then C.fill({a, b, q[i%#q+1], q[i]}, c, .25) else C.fill({a, b, {wx, wy}}, c, .25) end
  end
  if q then C.fill(q, top or g.top, .2) end
end
-- 葉の形の溝: P から Q へ、太さ w。両側の面が違う明るさになる
function G.leaf(P, Q, w, g, k, bulge)
  local dx, dy = Q[1]-P[1], Q[2]-P[2]; local l = sqrt(dx*dx+dy*dy); local ux, uy = dx/l, dy/l
  k = (k or 9)*3; bulge = bulge or .5
  local function off(t) local s = t < bulge and t/bulge*.5 or .5+(t-bulge)/(1-bulge)*.5; return w*sin(pi*s) end
  for side = -1, 1, 2 do
    local base = shine(atan(ux*side, -uy*side))
    for i = 0, k-1 do
      local t0, t1 = i/k, (i+1)/k
      local a = {P[1]+dx*t0, P[2]+dy*t0}; local b = {P[1]+dx*t1, P[2]+dy*t1}
      local o0, o1 = off(t0)*side, off(t1)*side
      local glint = .34*math.exp(-((t0+t1)/2-.62)^2*22)*(side > 0 and 1 or .5)
      C.fill({a, b, {b[1]-uy*o1, b[2]+ux*o1}, {a[1]-uy*o0, a[2]+ux*o0}}, ramp(g.ramp, base*.80+glint+.06*side), .45)
    end
  end
end
function G.ring(cx, cy, r, w, g, k, a0, a1)          -- 円い溝
  k = k or 180; a0 = a0 or 0; a1 = a1 or 2*pi
  for side = 0, 1 do
    for i = 0, k-1 do
      local a, b = a0+(a1-a0)*i/k, a0+(a1-a0)*(i+1)/k
      local r0, r1 = r-w+side*w, r+side*w
      C.fill({{cx+r0*cos(a), cy+r0*sin(a)},{cx+r1*cos(a), cy+r1*sin(a)},{cx+r1*cos(b), cy+r1*sin(b)},{cx+r0*cos(b), cy+r0*sin(b)}},
        ramp(g.ramp, shine((a+b)/2+(side == 0 and 0 or pi))), .2)
    end
  end
end
-- 皿を真上から。R は半径
function G.dish(cx, cy, R, g)
  local function base(r, a)
    local t = r/R; local lit = .5+.5*cos(a-G.light)
    return mix(mix(g.glow, g.top, min(1, t*1.25)), g.deep, max(0, t-.55)*1.5*(1-.55*lit))
  end
  local function P(a, r) return {cx+r*cos(a), cy+r*sin(a)} end
  for i = 0, 60 do
    local r = R*(1-i/61)
    for q = 0, 47 do
      local a, b = 2*pi*q/48, 2*pi*(q+1)/48
      C.fill({P(a, r), P(b, r), P(b, max(0, r-R/61-.6)), P(a, max(0, r-R/61-.6))}, base(r, (a+b)/2), .3)
    end
  end
  for i = 0, 71 do local a = 2*pi*i/72; G.leaf(P(a, R), P(a, R*.93), R*.030, g, 5, .2) end
  G.ring(cx, cy, R*.925, R*.009, g, 240)
  for i = 0, 23 do local a = 2*pi*(i+.5)/24; G.leaf(P(a, R*.912), P(a, R*.70), R*.036, g, 10, .40) end
  for i = 0, 23 do local a = 2*pi*i/24; G.leaf(P(a, R*.912), P(a, R*.665), R*.060, g, 14, .42) end
  G.ring(cx, cy, R*.655, R*.010, g, 220)
  -- 麻の葉の帯（半径は等比で縮めて、形がつぶれないようにする）
  local r1, r0, nn, uh = R*.645, R*.415, 30, sqrt(3)
  for i = 0, nn-1 do for j = 0, 1 do for _, t in ipairs(C.unit.asanoha.tiles) do
    local p = {}
    for m, v in ipairs(t) do p[m] = P(2*pi*(v[1]+i)/nn, r0*(r1/r0)^((v[2]+j*uh)/(2*uh))) end
    G.bevel(p, R*.0060, g, base((r0+r1)/2, 2*pi*i/nn), .06, .42)
  end end end
  G.ring(cx, cy, R*.405, R*.010, g, 180)
  -- 魚子の帯
  r1, r0, nn = R*.395, R*.262, 48; local m = 4
  for i = 0, nn-1 do for j = 0, m-1 do for k = 0, 1 do
    local u, v = i+.5+k*.5, j+.5+k*.5
    if v+.5 <= m+.01 then
      local function V(x, y) return P(2*pi*x/nn, r0*(r1/r0)^(y/m)) end
      G.bevel({V(u, v-.5), V(u+.5, v), V(u, v+.5), V(u-.5, v)}, R*.0065, g, base(r0, 0), .08, .30)
    end
  end end end
  G.ring(cx, cy, R*.252, R*.009, g, 140)
  for i = 0, 31 do local a = 2*pi*(i+.5)/32; G.leaf(P(a, R*.236), P(a, R*.10), R*.0125, g, 6, .3) end
  for i = 0, 15 do local a = 2*pi*i/16; G.leaf(P(a, R*.24), P(a, 0), R*.026, g, 10, .42) end
  G.bevel(C.regular(cx, cy, R*.034, 16, 0), R*.016, g, g.ramp[5][2])
end
-- 表紙: 白い机に置いた皿と、ガラスを通った光の影
function G.cover(W, Hh, name, bg)
  local g = G.get(name)
  bg = H(bg)
  local cx, cy, R = W-204, Hh*.478, 326       -- 題の欄（左から 372 まで）に影がかからない位置
  local tint = mix(bg, g.glow, .22)
  for i = 0, 40 do local t = i/40; C.fill(C.regular(cx-58, cy+50, R*.985*(1.10-.14*t), 120, 0), mix(bg, tint, t*t*(3-2*t))) end
  local keep = G.light; G.light = G.light+.6
  local function pale(f) return mix(tint, {1,1,1}, f) end
  G.dish(cx-58, cy+50, R*.955, {deep = pale(0), top = pale(.04), glow = pale(.3), ramp = {{0, mix(tint, g.glow, .10)},{.28, pale(.04)},{.52, pale(.42)},{.74, pale(.80)},{1, {1,1,1}}}})
  G.light = keep
  G.dish(cx, cy, R, g)
end
-- 扉: 削らないガラスの面に題、文様で削った面との境に円い溝か斜めの溝
local size = {kiku = 180, asanoha = 156, kagome = 104, nanako = 58, hexagon = 96, square = 74, tri = 120}
local groove = {nanako = 9, kagome = 13, hexagon = 13, square = 11}   -- 書いていない文様は角錐まで削る
function G.door(W, Hh, name, unit, shape)
  local g = G.get(name)
  if not C.unit[unit] then unit = "nanako" end
  local function base(x, y)
    local t = max(0, min(1, shape == "band" and .15+.8*y/Hh or x/W))
    return mix(g.deep, mix(g.top, g.glow, max(0, t-.62)*1.5), .15+.85*t)
  end
  if shape == "band" then for i = 0, 89 do local y = Hh*i/90; C.fill({{0,y},{W,y},{W,Hh},{0,Hh}}, base(0, y)) end
  else for i = 0, 119 do local x = W*i/120; C.fill({{x,0},{W,0},{W,Hh},{x,Hh}}, base(x, 0)) end end
  local s = size[unit] or 120
  local function cut(x0, y0, x1, y1, ox, oy)
    C.tile(unit, s, x0, y0, x1, y1, function(p) local x, y = C.center(p)
      if groove[unit] then G.bevel(p, groove[unit], g, mix(base(x, y), g.glow, .35*C.hash(x*.013, y*.017)), .14, .22) else G.bevel(p, 60, g, base(x, y)) end
    end, ox, oy)
  end
  local function arcpts(cx, cy, r, a0, a1, k) local p = {}; for i = 0, k do local a = a0+(a1-a0)*i/k; p[#p+1] = {cx+r*cos(a), cy+r*sin(a)} end; return p end
  if shape == "band" then                            -- 下へふくらむ帯: 遠くに中心のある大きな円
    local cx, cy, r = W/2, Hh*.56+1500, 1500
    local p = arcpts(cx, cy, r, -pi/2-.42, -pi/2+.42, 90)
    p[#p+1] = {W*1.5, Hh*1.5}; p[#p+1] = {-W*.5, Hh*1.5}
    C.clip(p)
    cut(0, Hh*.5, W, Hh, W/2, Hh*.56+s*.5)
    C.restore()
    G.ring(cx, cy, r, 5, g, 300, -pi/2-.42, -pi/2+.42); G.ring(cx, cy, r+18, 2.4, g, 300, -pi/2-.42, -pi/2+.42)
  elseif shape == "slant" then                       -- 斜めに落とした面
    local xa, xb = W*.66, W*.46
    C.clip{{xa,-2},{W+2,-2},{W+2,Hh+2},{xb,Hh+2}}
    cut(xb, 0, W, Hh, W*.75, Hh*.5)
    C.restore()
    local l = sqrt((xb-xa)^2+(Hh+4)^2); local nx, ny = -(Hh+4)/l, (xb-xa)/l
    for k, o in ipairs{0, 18} do local w = k == 1 and 5 or 2.4
      for side = 0, 1 do local c = ramp(g.ramp, shine(atan(ny, nx)+side*pi))
        local a, b = o+(side-1)*w, o+side*w
        C.fill({{xa+nx*a,-2+ny*a},{xa+nx*b,-2+ny*b},{xb+nx*b,Hh+2+ny*b},{xb+nx*a,Hh+2+ny*a}}, c, .2) end end
  elseif shape == "lens" then                        -- 円い窓
    local cx, cy, r = W-254, Hh/2, 196
    C.clip(C.regular(cx, cy, r, 140, 0)); cut(cx-r, cy-r, cx+r, cy+r, cx, cy); C.restore()
    G.ring(cx, cy, r, 6, g, 240); G.ring(cx, cy, r+20, 2.6, g, 240)
    for i = 0, 47 do local a = 2*pi*i/48
      G.leaf({cx+(r+30)*cos(a), cy+(r+30)*sin(a)}, {cx+(r+58)*cos(a), cy+(r+58)*sin(a)}, 9, g, 4, .35) end
  else                                               -- arc: 右から大きな円弧
    local cx, cy, r = W+170, Hh/2, 640
    local p = arcpts(cx, cy, r, pi*1.24, pi*.76, 90)
    p[#p+1] = {W+2, Hh*2}; p[#p+1] = {W+2, -Hh}
    C.clip(p); cut(W-500, 0, W, Hh, W-360, 0); C.restore()
    G.ring(cx, cy, r, 5, g, 420); G.ring(cx, cy, r+18, 2.4, g, 420)
  end
end
-- 隅の飾り: 用紙の右上の角を中心にした小さな皿（絵の大きさは R×R、右上が中心）
function G.corner(R, name)
  local g = G.get(name)
  local function P(a, r) return {R+r*cos(a), r*sin(a)} end
  for i = 0, 26 do C.fill(C.regular(R, 0, R*(1-i/27), 96, 0), mix(g.deep, g.glow, .30+.62*(i/26)), .3) end
  for i = 0, 47 do local a = 2*pi*i/48; G.leaf(P(a, R*1.0), P(a, R*.88), R*.045, g, 3, .25) end
  G.ring(R, 0, R*.865, R*.018, g, 160)
  for i = 0, 15 do local a = 2*pi*(i+.5)/16; G.leaf(P(a, R*.835), P(a, R*.52), R*.060, g, 6, .38) end
  for i = 0, 15 do local a = 2*pi*i/16; G.leaf(P(a, R*.84), P(a, R*.44), R*.088, g, 8, .40) end
  G.ring(R, 0, R*.42, R*.018, g, 100)
  for i = 0, 15 do local a = 2*pi*i/16; G.leaf(P(a, R*.40), P(a, 0), R*.058, g, 6, .45) end
end
-- 文様の板（図・棒グラフ・字の中身）。bw は溝の幅（0 なら角錐）
function G.pattern(w, h, name, unit, s, ox, oy, bw)
  local g = G.get(name)
  if not C.unit[unit] then unit = "nanako" end               -- 青海波は螺鈿だけ
  C.fill({{0,0},{w,0},{w,h},{0,h}}, g.top)
  C.tile(unit, s, 0, 0, w, h, function(p)
    local cx, cy = C.center(p)
    G.bevel(p, bw > 0 and bw or 200, g, mix(g.top, g.glow, .25+.75*C.hash(cx*.013, cy*.017)))
  end, ox, oy)
end
-- 縁だけ斜めに削った板（コードの枠・濃い箱）
function G.pane(w, h, name, b)
  local g = G.get(name)
  G.bevel({{0,0},{w,0},{w,h},{0,h}}, b, g, g.deep, 0)
  for i = 0, 59 do local a = b+(w-2*b)*i/60
    C.fill({{a,b},{w-b,b},{w-b,h-b},{a,h-b}}, mix(g.deep, g.top, .15+.75*(i/60)^1.6)) end
end
-- 箱の縁: 四方を斜めに削ったガラスの帯（中は塗らない）
function G.rim(w, h, name, b)
  local g = G.get(name)
  local o, q = {{0,0},{w,0},{w,h},{0,h}}, {{b,b},{w-b,b},{w-b,h-b},{b,h-b}}
  local a = {-pi/2, 0, pi/2, pi}
  for i = 1, 4 do C.fill({o[i], o[i%4+1], q[i%4+1], q[i]}, ramp(g.ramp, shine(a[i]))) end
end
-- 題字だけのページの地: 上下に文様の帯
function G.ground(W, Hh, name, unit)
  local g = G.get(name)
  for i = 0, 89 do local y = Hh*i/90; C.fill({{0,y},{W,y},{W,Hh},{0,Hh}}, mix(g.deep, g.top, .25+.75*sin(pi*i/89))) end
  local s = 58
  for k = 0, 1 do
    local y0 = k == 0 and 0 or Hh-s*1.5
    C.clip{{0,y0},{W,y0},{W,y0+s*1.5},{0,y0+s*1.5}}
    C.tile(unit, s, 0, y0, W, y0+s*1.5, function(p) local x, y = C.center(p); G.bevel(p, 9, g, mix(g.top, g.glow, .4*C.hash(x*.013, y*.017)), .14, .22) end, W/2, k == 0 and 0 or Hh)
    C.restore()
    local y = k == 0 and s*1.5 or y0
    local o = k == 0 and 1 or -1
    for _, d in ipairs{{0, 5}, {16, 2.4}} do for side = 0, 1 do
      local a, b = y+o*d[1]+(side-1)*d[2], y+o*d[1]+side*d[2]
      C.fill({{0,a},{W,a},{W,b},{0,b}}, ramp(g.ramp, shine(-pi/2+side*pi)))
    end end
  end
end
end

------------------------------------------------------------------ 螺鈿
do
local R = {}
C.raden = R
local H = C.hex
R.black = H"08080B"                                  -- 漆の色（地）
R.turn = 0                                           -- 見る角度。動かすと色が流れる（1 で一回り）
-- 貝の色。t が 1 進むと一回りする。銀 → 青緑 → 藍 → すみれ → 薄紅 → 銀
local cyc
function R.setshell(list)
  cyc = {}
  local n = #list
  for i, c in ipairs(list) do cyc[i] = {(i-1)/n, H(c)} end
  cyc[n+1] = {1, H(list[1])}
end
R.setshell{"EAF6EE","9BE4D3","3FB9BC","2F7DBD","5459AE","9C68B4","DE9ABB","F7DEDB"}
function R.shell(t, light)
  t = t+R.turn
  local c = C.ramp(cyc, t-floor(t))
  light = light or 1
  if light < 1 then return mix(R.black, c, light) else return mix(c, {1,1,1}, light-1) end
end
local function thick(x, y)                           -- 色のうねり
  return 1.15*C.noise(x*.0058+3, y*.0080+7)+.55*C.noise(x*.017+y*.010, y*.022)+.05*sin(x*.030+y*.055)
end
-- 割貝: ずらした格子を三角形に割って、1片ごとに色を変える。gray なら色を抜く
function R.mosaic(x0, y0, x1, y1, s, gap, light, gray, keep)
  local nx, ny = floor((x1-x0)/s)+2, floor((y1-y0)/s)+2
  local function V(i, j)
    local jx, jy = C.hash(i*1.3+11, j*2.7+5)-.5, C.hash(i*3.1+2, j*1.9+9)-.5
    return {x0+(i-.5+(j%2)*.5)*s+jx*s*.62, y0+(j-.5)*s*.9+jy*s*.62}
  end
  for j = 0, ny+1 do for i = -1, nx do
    local a, b, c, d = V(i, j), V(i+1, j), V(i, j+1), V(i+1, j+1)
    local T = j%2 == 0 and {{a, b, c}, {b, d, c}} or {{a, b, d}, {a, d, c}}
    for k, t in ipairs(T) do
      local cx, cy = C.center(t)
      local h = C.hash(i*5.1+k*3.3, j*4.7)
      local q = C.inset(t, gap)
      if q and (not keep or keep(cx, cy, h)) then
        local c = R.shell(thick(cx, cy)+(h-.5)*.16, light+.46*C.hash(i*2.2, j*7.7+k))
        if gray then local v = (c[1]+c[2]+c[3])/3; c = mix(R.black, {v*.93, v*.97, v}, .62) end
        C.fill(q, c)
      end
    end
  end end
end
-- 1片の貝。向きの違う細い筋（成長線）で少しずつ色を変える。u は片ごとの色のずれ
function R.piece(p, gap, i, j, k, u, light)
  local cx, cy = C.center(p)
  local base = thick(cx*1.7, cy*1.7)+(u or .5)*C.hash(i*3+k, j*5)
  local q = C.inset(p, gap); if not q then return end
  light = light or .72
  C.fill(q, R.shell(base+.2, light+.13))
  local ang = pi*C.hash(i*2+k*7, j*3+1); local ux, uy = cos(ang), sin(ang)
  local L = 0; for _, v in ipairs(q) do L = max(L, sqrt((v[1]-cx)^2+(v[2]-cy)^2)) end
  local N = max(6, floor(L/1.9))
  C.clip(C.inset(q, .3) or q)
  for t = 0, N-1 do
    local f0, f1 = (t/N-.5)*2*L, ((t+1)/N-.5)*2*L
    local w0 = C.noise(t*.35*44/N+i*9, j*7+k)
    C.fill({{cx+ux*f0-uy*L, cy+uy*f0+ux*L},{cx+ux*f1-uy*L, cy+uy*f1+ux*L},{cx+ux*f1+uy*L, cy+uy*f1-ux*L},{cx+ux*f0+uy*L, cy+uy*f0-ux*L}},
      R.shell(base+.42*(t/N)*min(1, L/50)+.10*w0, light+.40*w0), .3)
  end
  C.restore()
end
-- 微塵貝: 細かい貝の粉。dens(x, y) は 0〜1
function R.dust(W, Hh, N, dens, smin, smax)
  for _ = 1, N do
    local x, y = C.rnd()*W, C.rnd()*Hh
    local p = dens(x, y)
    if C.rnd() < p then
      local r, a, k = smin+(smax-smin)*C.rnd()^3, C.rnd()*6.28, 3+floor(C.rnd()*2.99)
      C.fill(C.regular(x, y, r, k, a), R.shell(thick(x, y)+C.rnd()*.3, .22+.85*min(1, p*1.5)*C.rnd()))
    end
  end
end
-- 斜めに流れる粉。box = {x0, y0, x1, y1} は字の場所で、粉を置かない
function R.flow(W, Hh, box, N, c0, slope, width)
  C.seed(20261218)
  R.dust(W, Hh, N or 15000, function(x, y)
    if box and x > box[1] and x < box[3] and y > box[2] and y < box[4] then return 0 end
    local d = (y-((c0 or .796)*Hh+(slope or -.42)*x+60*sin(x*.006+.6)))/(width or 120)
    return .72*math.exp(-d*d*1.6)*(.35+.65*C.noise(x*.011, y*.017))+.012
  end, .5, 3.1)
end
-- 青海波の帯。fade(x, y) が 0 なら貝なし、1 ならすべて
function R.seigaiha(x0, y0, x1, y1, r, fade)
  for j = floor(y0/(r*.5))-1, floor(y1/(r*.5))+3 do
    for i = floor(x0/r)-1, floor(x1/r)+1 do
      local cx, cy = i*r+(j%2)*r/2, j*r*.5+r*.31
      local f = max(0, min(1, fade(cx, cy)))
      if f > 0 then C.fill(C.regular(cx, cy, r*.5+1.6, 60, 0), R.black) end
      if f > 0 then for b = 0, 3 do
        local r1 = r*.5*(1-b*.235); local r0 = r1-r*.0575
        local n = floor(26*(1-b*.2)*sqrt(r/96)+.5)
        for k = 0, n-1 do
          local a, a2, h = -pi*(k+.06)/n, -pi*(k+.94)/n, C.hash(i*7+k, j*13+b)
          if h < f*1.25 then
            local x, y = cx+r1*cos(a), cy+r1*sin(a)
            C.fill({{cx+r0*cos(a), cy+r0*sin(a)},{x,y},{cx+r1*cos(a2), cy+r1*sin(a2)},{cx+r0*cos(a2), cy+r0*sin(a2)}},
              R.shell(thick(x, y)+(h-.5)*.16, .60+.48*C.hash(k, i+j*3)))
          end
        end
      end end
    end
  end
end
-- 多角形の文様。fade の小さいところでは片が縮み、散って消える
local size = {asanoha = 132, hexagon = 92, kagome = 104, tri = 104, square = 80, nanako = 84, kiku = 190}
function R.scatter(unit, x0, y0, x1, y1, fade, ox, oy)
  local s = size[unit] or 100
  C.tile(unit, s, x0, y0, x1, y1, function(p, i, j, k)
    local cx, cy = C.center(p); local f = max(0, min(1, fade(cx, cy)))
    local h = C.hash(i*3.7+k, j*5.3+k*2)
    if h < f*1.3 then
      local z = min(1, .30+f*1.15); local a = (1-z)*(h-.5)*5
      local dx, dy = (1-z)*60*(C.hash(i+k, j)-.5), (1-z)*60*(C.hash(j+k, i)-.5)
      local q = {}
      for m, v in ipairs(p) do local x, y = (v[1]-cx)*z, (v[2]-cy)*z
        q[m] = {cx+dx+x*cos(a)-y*sin(a), cy+dy+x*sin(a)+y*cos(a)} end
      R.piece(q, 1.3, i, j, k, .5, .62+.14*f)
    end
  end, ox, oy)
end
-- 表紙: 月と波。mark のあるときは粉だけ
function R.cover(W, Hh, mark, b0, b1, b2, b3)
  C.fill({{0,0},{W,0},{W,Hh},{0,Hh}}, R.black)
  R.flow(W, Hh, {b0, b1, b2, b3})
  if mark then return end
  local cx, cy, r = W-262, Hh*.42, 178
  C.fill(C.regular(cx, cy, r+3, 160, 0), R.black)
  C.clip(C.regular(cx, cy, r, 160, 0)); R.mosaic(cx-r, cy-r, cx+r, cy+r, 21, .3, .70); C.restore()
  R.seigaiha(W*.42, Hh*.66, W, Hh, 96, function(x, y)
    local crest = Hh*.74+34*sin(x*.0095+1.2)
    return y < crest and 0 or min((x-W*.42)/190, 1) end)
end
function R.door(W, Hh, unit, shape)
  C.fill({{0,0},{W,0},{W,Hh},{0,Hh}}, R.black)
  local fade = function(x, y) return (x-W*.49)/(W*.34) end
  if shape == "band" then fade = function(x, y) return (y-Hh*.52)/(Hh*.34) end
  elseif shape == "slant" then fade = function(x, y) return (x+.62*(y-Hh/2)-W*.60)/(W*.24) end
  elseif shape == "lens" then
    local cx, cy = W-262, Hh/2
    fade = function(x, y) return (236-sqrt((x-cx)^2+(y-cy)^2))/70 end
  end
  if unit == "seigaiha" then R.seigaiha(0, 0, W, Hh, 96, fade)
  else R.scatter(unit, 0, 0, W, Hh, fade, W-262, Hh/2) end
end
-- 隅の飾り: 右上の角を中心にした貝の弧。外へ行くほど片が欠ける（絵の大きさは S×S）
function R.corner(S)
  for b = 0, 6 do
    local r1 = S*(.93-b*.125); local r0 = r1-S*.075
    local n = max(3, floor(r1*1.5708/9))
    for k = 0, n-1 do
      local a, a2 = pi/2+pi/2*(k+.07)/n, pi/2+pi/2*(k+.93)/n
      if C.hash(k*3+b, b*7) > .62-b*.13 then
        local x, y = S+r1*cos(a), r1*sin(a)
        C.fill({{S+r0*cos(a), r0*sin(a)},{x,y},{S+r1*cos(a2), r1*sin(a2)},{S+r0*cos(a2), r0*sin(a2)}},
          R.shell(thick(x*4, y*4)+.1*C.hash(k, b), .55+.5*C.hash(k, b*3)))
      end
    end
  end
end
function R.pattern(w, h, unit, s, ox, oy, gap)
  C.fill({{0,0},{w,0},{w,h},{0,h}}, R.black)
  if unit == "seigaiha" then return R.seigaiha(0, 0, w, h, s, function() return 1 end) end
  C.tile(unit, s, 0, 0, w, h, function(p, i, j, k) R.piece(p, gap, i, j, k) end, ox, oy)
end
-- 細い帯: 貝の小片を1列に並べる
function R.strip(w, h, b)
  b = b or 16
  local n = max(1, floor(w/b+.5))
  for i = 0, n-1 do local x0, x1 = w*(i+.04)/n, w*(i+.96)/n
    C.fill({{x0,0},{x1,0},{x1,h},{x0,h}}, R.shell(thick(x0*1.3, h*7)+.12*C.hash(i, w), .7+.4*C.hash(i*3, w))) end
end
function R.bar(w, h, s, gray)                        -- 棒: 割貝を敷く。gray なら色を抜く
  C.clip{{0,0},{w,0},{w,h},{0,h}}; R.mosaic(0, 0, w, h, s, .5, .74, gray); C.restore()
end
function R.ground(W, Hh)                             -- 題字だけのページの地: 上下の端で波が散る
  C.fill({{0,0},{W,0},{W,Hh},{0,Hh}}, R.black)
  R.seigaiha(0, 0, W, Hh, 80, function(x, y) return (abs(y-Hh/2)-Hh*.30)/(Hh*.13) end)
end
function R.frame(w, h, b, face)                      -- 四方を貝の帯で縁取った面
  C.fill({{0,0},{w,0},{w,h},{0,h}}, H(face))
  local function run(ax, ay, bx, by, nx, ny)
    local l = sqrt((bx-ax)^2+(by-ay)^2); local n = max(1, floor(l/16))
    for i = 0, n-1 do local f0, f1 = (i+.04)/n, (i+.96)/n
      local mx, my, ex, ey = ax+(bx-ax)*f0, ay+(by-ay)*f0, ax+(bx-ax)*f1, ay+(by-ay)*f1
      C.fill({{mx,my},{ex,ey},{ex+nx*b,ey+ny*b},{mx+nx*b,my+ny*b}}, R.shell(thick(mx, my)+.12*C.hash(i, ax+ay), .7+.4*C.hash(i*3, bx))) end
  end
  run(0, 0, w, 0, 0, 1); run(0, h-b, w, h-b, 0, 1)
  run(0, b+.6, 0, h-b-.6, 1, 0); run(w-b, b+.6, w-b, h-b-.6, 1, 0)
end
end

saiku.craft = C
return C
