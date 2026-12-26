local feature = luatexja.jfont.jfm_feature or {}
local bounds = BOUNDS.regular
for weight, b in pairs(BOUNDS) do if feature[weight] then bounds = b end end
local side = feature.heading and 6 or 8          -- 字の左右に残す余白の上限
local kanji_side = feature.light and side * .8 or side   -- 細い字は、同じ余白でも漢字の間が広く見える
local HEIGHT, DEPTH = feature.heading and .78 or .80, feature.heading and 0 or .20

local CLOSE, OPEN = {}, {}                       -- 閉じる約物は右、開く括弧は左の余白を多めに残す
for _, c in utf8.codes("、。，．）」』】〕〉》") do CLOSE[c] = true end
for _, c in utf8.codes("（「『【〔〈《") do OPEN[c] = true end

local jfm = {
  dir = "yoko", zw = 1.0, zh = 1.0,
  kanjiskip = { 0, .02, 0 }, xkanjiskip = { .18, .04, .03 },
  [0] = { align = "left", left = 0, down = 0, width = 1.0, height = HEIGHT, depth = DEPTH, italic = 0 },
}
local class, kern = {}, {}
local function round(x) return math.floor(x + .5) end
for _, b in ipairs(bounds) do
  local w, l, r, chars = b[1], b[2], b[3], b[4]
  for _, c in utf8.codes(chars) do
    local kanji = c >= 0x4E00 and c <= 0x9FFF
    local s = kanji and kanji_side or side
    local L = math.min(l, OPEN[c] and 20 or s)
    local R = math.min(r, CLOSE[c] and 26 or s)
    local width, left = round(w - l - r + L + R), round(l - L)
    -- 行頭では、残した余白のぶんだけ左へ寄せて、字の左端を版面にそろえる（漢字は動かさない）
    local flush = kanji and 0 or round(math.max(L - 2, 0))
    local key = width .. " " .. left .. " " .. flush
    if not class[key] then
      jfm[#jfm + 1] = { chars = {}, align = "left", left = left / 100, down = 0,
                        width = width / 100, height = HEIGHT, depth = DEPTH, italic = 0 }
      class[key] = jfm[#jfm]
      if flush > 0 then kern[#jfm] = -flush / 100 end
    end
    table.insert(class[key].chars, c)
  end
end
jfm[#jfm + 1] = { chars = { "boxbdd" }, align = "left", left = 0, down = 0,
                  width = 0, height = 0, depth = 0, italic = 0, kern = kern }

luatexja.jfont.define_jfm(jfm)
