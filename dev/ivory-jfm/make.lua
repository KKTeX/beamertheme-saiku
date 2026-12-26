-- look=ivory の和文の字間の表 tex/jfm-saikuivory.lua を、Noto Sans JP の字形の外形から作り直す
--   texlua dev/ivory-jfm/make.lua <NotoSansJP-*.otf のあるフォルダ> > tex/jfm-saikuivory.lua
-- 字ごとに、左右の余白（字送りの枠から字形の端まで。1/100 em）を測り、同じ組をまとめて書く。
-- 余白をどこまで詰めるかは、表の側（tex/jfm-saikuivory.lua の後半 = tail.lua）が決める。
local dir = arg[1]
local here = arg[0]:match("^(.*/)") or "./"
local function rd(x) return math.floor(x * 100 + .5) end
local function measure(path)
  local f = assert(fontloader.open(path)); local t = fontloader.to_table(f)
  local gl, u = t.glyphs, t.units_per_em
  if t.subfonts and #t.subfonts > 0 then
    u = t.subfonts[1].units_per_em or u; gl = {}
    for _, s in ipairs(t.subfonts) do for k, v in pairs(s.glyphs) do gl[k] = v end end
  end
  if not u or u == 0 then u = 1000 end
  local set, ord = {}, {}
  for cp, g in pairs(t.map.map) do
    local kanji = cp >= 0x4e00 and cp <= 0x9fff
    -- 引用符・ダッシュ・ギリシャ文字・半角の仮名など、和文の字として組まれ、字幅が全角でないもの
    local narrow = gl[g] and rd(gl[g].width / u) ~= 100
      and ((cp >= 0xa1 and cp <= 0x24f) or (cp >= 0x370 and cp <= 0x52f)
        or (cp >= 0x2010 and cp <= 0x2bff) or (cp >= 0xff61 and cp <= 0xff9f))
    if (kanji or (cp >= 0x3001 and cp <= 0x30ff) or (cp >= 0xff01 and cp <= 0xff5e) or narrow) and gl[g] then
      local b, w = gl[g].boundingbox, gl[g].width / u
      local l, r = b[1] / u, w - b[3] / u
      -- 漢字は、余白が左右とも .04 em 以下なら詰めないので書かない
      if b[3] > b[1] and not (kanji and rd(l) <= 4 and rd(r) <= 4) then
        local k = string.format("%d,%d,%d", rd(w), rd(l), rd(r))
        if not set[k] then set[k] = {}; ord[#ord + 1] = k end
        table.insert(set[k], cp)
      end
    end
  end
  table.sort(ord)
  local o = {}
  for _, k in ipairs(ord) do
    table.sort(set[k]); local s = {}
    for i, c in ipairs(set[k]) do
      -- 結合する記号と " \ は番号で書く
      if (c >= 0x302a and c <= 0x302f) or c == 0x3099 or c == 0x309a then s[i] = string.format("\\u{%X}", c) else s[i] = utf8.char(c) end
    end
    o[#o + 1] = string.format('{%s,"%s"}', k, table.concat(s))
  end
  return table.concat(o, ",\n")
end
local function read(p) local h = assert(io.open(p)); local s = h:read("a"); h:close(); return s end
io.write((read(here .. "head.lua")))
io.write("local BOUNDS = {\n")
for _, w in ipairs{"Light", "DemiLight", "Regular", "Medium", "Bold"} do
  io.write(w:lower(), " = {\n", measure(dir .. "/NotoSansJP-" .. w .. ".otf"), "},\n")
end
io.write("}\n\n", (read(here .. "tail.lua")))
