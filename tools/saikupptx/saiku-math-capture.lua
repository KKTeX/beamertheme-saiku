-- Used only in a private temporary PDF for --editable. Numbers, fractions
-- and scripts still have a tree here. After shipout they are just glyphs.
-- The result is the small LaTeX subset that omml.py understands.
local U=utf8.char
local current, pointsize, shown, base
local letters={}
local function list(s,first)
  local t,i={},first or 0
  for w in s:gmatch("%S+") do t[i]=w i=i+1 end
  return t
end
-- 7-bit mathematics fonts of TeX. "?" has no counterpart.
local OML=list([[Γ Δ Θ Λ Ξ Π Σ Υ Φ Ψ Ω α β γ δ ϵ ζ η θ ι κ λ μ ν ξ π ρ σ τ υ ϕ χ ψ ω ε ϑ ϖ ϱ ς φ
 ↼ ↽ ⇀ ⇁ ? ? ▷ ◁ 0 1 2 3 4 5 6 7 8 9 . , < / > ⋆ ∂]])
for i=0x41,0x5A do OML[i]=U(i) OML[i+32]=U(i+32) end
OML[0x5B]="♭" OML[0x5C]="♮" OML[0x5D]="♯" OML[0x5E]="⌣" OML[0x5F]="⌢" OML[0x60]="ℓ"
OML[0x7B]="ı" OML[0x7C]="ȷ" OML[0x7D]="℘"
local OMS=list([[- ⋅ × ∗ ÷ ⋄ ± ∓ ⊕ ⊖ ⊗ ⊘ ⊙ ◯ ∘ ∙ ≍ ≡ ⊆ ⊇ ≤ ≥ ⪯ ⪰ ∼ ≈ ⊂ ⊃ ≪ ≫ ≺ ≻
 ← → ↑ ↓ ↔ ↗ ↘ ≃ ⇐ ⇒ ⇑ ⇓ ⇔ ↖ ↙ ∝ ′ ∞ ∈ ∋ △ ▽ ? ? ∀ ∃ ¬ ∅ ℜ ℑ ⊤ ⊥ ℵ]])
for i=0x41,0x5A do OMS[i]="\\mathcal{"..U(i).."}" end
for i,c in pairs(list([[∪ ∩ ⊎ ∧ ∨ ⊢ ⊣ ⌊ ⌋ ⌈ ⌉ \{ \} ⟨ ⟩ | ‖ ↕ ⇕ \backslash ≀ √ ⨿ ∇ ∫ ⊔ ⊓ ⊑ ⊒ § † ‡ ¶ ♣ ♢ ♡ ♠]],0x5B)) do
  OMS[i]=c
end
OMS[0x36]="\\not "
OMS[0x37]="\\mapstochar "
OMS[0x6E]="\\backslash "
local OMX={}
for i,c in pairs(list([[( ) [ ] ⌊ ⌋ ⌈ ⌉ \{ \} ⟨ ⟩ | ‖ / \backslash ( ) ( ) [ ] ⌊ ⌋ ⌈ ⌉ \{ \} ⟨ ⟩ / \backslash]])) do OMX[i]=c end
for i,c in pairs(list([[⨆ ⨆ ∮ ∮ ⨀ ⨀ ⨁ ⨁ ⨂ ⨂ ∑ ∏ ∫ ⋃ ⋂ ⨄ ⋀ ⋁ ∑ ∏ ∫ ⋃ ⋂ ⨄ ⋀ ⋁ ∐ ∐]],0x46)) do OMX[i]=c end
local GREEK=list("Γ Δ Θ Λ Ξ Π Σ Υ Φ Ψ Ω")
local ESCAPE={["{"]="\\{",["}"]="\\}",["%"]="\\%",["#"]="\\#",["$"]="\\$",["&"]="\\&",["_"]="\\_",
  ["\\"]="\\backslash ",["^"]="\\textasciicircum ",["~"]="\\textasciitilde "}
local fonts={}
local function fontinfo(id)
  if fonts[id]==nil then
    local f=font.getfont(id) or {}
    local name=(f.psname or f.name or ""):lower():gsub(".*/","")
    -- MathConstants say nothing: some packages add them to TeX's own fonts.
    local legacy=f.format~="opentype" and f.format~="truetype"
    if (f.filename or ""):lower():match("%.[ot]t[fc]$") then legacy=false end
    local r={slant=((f.parameters or {}).slant or 0)~=0,bold=name:match("bx") or name:match("bold") or name:match("demi") or name:match("black") or name:match("mib") or name:match("mbsy"),
      sans=name:match("ss%a*%d") or name:match("sans") or name:match("gothic") and true or false}
    if legacy or f.type=="virtual" then
      if name:match("cmmi") or name:match("lmmi") or name:match("^eurm") then r.map=OML r.slant=true
      elseif name:match("cmsy") or name:match("lmsy") or name:match("cmbsy") then r.map=OMS
      elseif name:match("cmex") or name:match("lmex") then r.map=OMX
      elseif name:match("msbm") then r.bb=true
      elseif name:match("msam") or name:match("wasy") or name:match("stmary") then r.none=true
      else r.ot1=true end
    end
    fonts[id]=r
  end
  return fonts[id]
end
local function family(fam)
  local id=node.family_font(fam or 0,2)
  if not id or id==0 then id=node.family_font(fam or 0,0) end
  return fontinfo(id)
end
local function sign(char,fam)
  local f=family(fam)
  if f.none then error("symbol font",0) end
  if f.map then
    local c=f.map[char]
    if not c or c=="?" then error("symbol",0) end
    if f.bold and f.map==OML and utf8.len(c)==1 then return "\\bm{"..c.."}" end
    return c
  end
  if f.bb then
    if char>=0x41 and char<=0x5A then return "\\mathbb{"..U(char).."}" end
    error("symbol",0)
  end
  if char<32 then
    if f.ot1 and GREEK[char] then return GREEK[char] end
    error("encoded font",0)
  end
  local c=U(char)
  if ESCAPE[c] then return ESCAPE[c] end
  if c:match("^%a$") and not f.slant or c:match("^%d$") and f.bold then
    return (f.bold and "\\mathbf{" or "\\mathrm{")..c.."}"
  end
  return c
end
local function character(char,fam)
  local c=sign(char,fam)
  if c:match("^%a$") or c:match("^\\%a+{%a}$") then
    local kind=family(fam).sans and 1 or 2
    -- Variables decide. Names such as "log" can come from another family.
    letters[kind]=(letters[kind] or 0)+(family(fam).slant and 100 or 1)
  end
  return c
end
-- The beginning of a coloured part, from the operators of the PDF.
local function colored(data)
  data=tostring(data)
  local v={data:match("^%s*([%d.]+)%s+([%d.]+)%s+([%d.]+)%s+rg%f[%W]")}
  if #v==0 then v={data:match("^%s*([%d.]+)%s+([%d.]+)%s+([%d.]+)%s+([%d.]+)%s+k%f[%W]")} end
  if #v==0 then v={data:match("^%s*([%d.]+)%s+g%f[%W]")} v[2],v[3]=v[1],v[1] end
  if #v==0 then return end
  for i=1,#v do v[i]=string.format("%02X",math.floor(math.max(0,math.min(1,tonumber(v[i]) or 0))*255+0.5)) end
  return "\\saikucolor{"..table.concat(v).."}{"
end
-- \textcolor inside a formula. Every list closes what it has opened.
local function tint(n,open)
  if n.subtype~=node.subtype("pdf_colorstack") then return end
  if n.command==1 then
    local start=colored(n.data)
    open[#open+1]=start and "}" or ""
    return start
  elseif n.command==2 and #open>0 then return table.remove(open) end
end
-- luacolor numbers the colours and gives every node its number.
local INKS,inks,shade={}
local INK=luatexbase.new_attribute("saiku.pptx.ink")
do
  local package=oberdiek and oberdiek.luacolor
  local get=package and package.getvalue
  if get and package.getattribute then
    inks=package.getattribute()
    package.getvalue=function(data)
      local n=get(data)
      INKS[n]=data
      return n
    end
  end
end
local function ink(n) return inks and node.get_attribute(n,inks) end
-- Opens and closes coloured parts of one list. Without a colour it closes.
local function painter(s)
  local outer,open=shade,false
  return function(c)
    c=c or outer
    if c==shade then return end
    if open then s[#s+1]="}" open=false end
    shade=outer
    local start=c~=outer and INKS[c] and colored(INKS[c])
    if start then s[#s+1]=start open=true shade=c end
  end
end
-- Text and tables inside a formula are boxes that TeX has already set.
local function captured(n)
  if n.id==node.id("whatsit") and node.types and n.data and type(n.data)=="string" then
    local hex=n.data:match("^/SAIKUMath.*/Text <(%x*)>")
    if hex then return (hex:gsub("%x%x",function(h) return string.char(tonumber(h,16)) end)) end
  end
end
local content
local function words(head)
  local s,text,open={},{},{}
  local paint=painter(s)
  local function flush()
    if #text>0 then s[#s+1]="\\text{"..table.concat(text).."}" text={} end
  end
  local n,skip=head,0
  while n do
    local t=node.type(n.id)
    local found=captured(n)
    if found then
      flush() paint(node.get_attribute(n,INK))
      s[#s+1]=found skip=1
    elseif skip>0 then
      if t=="whatsit" and n.data=="EMC" then skip=0 end
    elseif t=="whatsit" then
      local mark=tint(n,open)
      if mark then flush() s[#s+1]=mark end
    elseif t=="glyph" and fontinfo(n.font).map then
      -- The four pieces of a horizontal brace
      if fontinfo(n.font).map~=OMX or n.char<0x7A or n.char>0x7D then error("text font",0) end
      flush() paint() s[#s+1]="\1"
    elseif t=="glyph" then
      if n.char<32 then error("text font",0) end
      if (ink(n) or shade)~=shade then flush() paint(ink(n)) end
      local c=U(n.char)
      text[#text+1]=ESCAPE[c] or c
    elseif t=="glue" then
      if (n.width or 0)>65536 then text[#text+1]=" " end
    elseif t=="hlist" or t=="vlist" then
      if n.head then flush() paint() s[#s+1]=content(n) end
    elseif t=="disc" then
      if n.replace then flush() paint() s[#s+1]=words(n.replace) end
    elseif t=="rule" then
      if n.width~=0 and (n.height+n.depth)~=0 then error("rule",0) end
    end
    n=n.next
  end
  flush() paint()
  local r=table.concat(s)..table.concat(open)
  return r:match("^\\text{%s*}$") and "" or r
end
-- Which side of a cell has no stretchable space, and the space at both ends.
local function side(cell)
  local function spring(n,step)
    local room,free=0
    while n do
      local t,inside=node.type(n.id),captured(n)
      if t=="glue" then
        if (n.stretch_order or 0)>0 then free=true else room=room+n.width end
      elseif t=="kern" then room=room+n.kern
      -- @{\quad} is a formula of its own.
      elseif t=="glyph" or t=="disc" or inside and inside:gsub("\\quad",""):gsub("\\enspace",""):match("%S")
        or (t=="hlist" or t=="vlist" or t=="rule") and n.width~=0 then return free or false,room end
      n=n[step]
    end
  end
  local left,before=spring(cell.head,"next")
  if left==nil then return end
  local right,after=spring(node.tail(cell.head),"prev")
  return left==right and "c" or left and "r" or "l",before,after
end
content=function(box)
  if box.id~=node.id("vlist") then return words(box.head) end
  local rows,wide,sides,gaps={},1,{},{}
  for row in node.traverse(box.head) do
    local t=node.type(row.id)
    if t=="hlist" or t=="vlist" then
      local cells={}
      local plain,last=true
      for cell in node.traverse(row.head) do
        if node.type(cell.id)=="hlist" and cell.subtype==5 then
          local at,where,before,after=#cells+1,side(cell)
          sides[at]=sides[at] or where
          if last and before then gaps[at]=math.max(gaps[at] or 0,last+before) end
          last=after
          -- Space between the columns belongs to the table.
          cells[#cells+1]=words(cell.head):gsub("[%s]*\\quad%s*$",""):gsub("%s*\\enspace%s*$",""):gsub("\\text{%s*}$",""):gsub("^\\text{%s*}","") plain=false
        end
      end
      if plain then cells={content(row)} end
      if #cells>wide then wide=#cells end
      rows[#rows+1]=table.concat(cells,"&")
    elseif t=="rule" then error("rule",0) end
  end
  local function brace(s) return s and s:gsub("\\text{%s*}",""):gsub("\\saikucolor{%x+}{(\1*)}","%1"):match("^\1+$") end
  if #rows==0 then return "" end
  if #rows==2 and brace(rows[2]) then return "\\underbrace{"..rows[1].."}" end
  if #rows==2 and brace(rows[1]) then return "\\overbrace{"..rows[2].."}" end
  if #rows==1 and wide==1 then return rows[1] end
  local columns,em="",(pointsize>0 and pointsize or 10)*65536
  for i=1,wide do
    if i>1 then columns=columns..string.format("@%.2f",(gaps[i] or 0)/em) end
    columns=columns..(sides[i] or "c")
  end
  if not columns:match("[lr]") then return "\\begin{matrix}"..table.concat(rows,"\\\\").."\\end{matrix}" end
  return "\\begin{array}{"..columns.."}"..table.concat(rows,"\\\\").."\\end{array}"
end
local ACCENT={[0x302]="hat",[0x303]="tilde",[0x304]="bar",[0x305]="overline",[0x20d7]="vec",[0x307]="dot",
  [0x308]="ddot",[0x30C]="check",[0x306]="breve",[0x301]="acute",[0x300]="grave",[0x23DE]="overbrace"}
local OLD={[0x5E]="hat",[0x7E]="tilde",[0x16]="bar",[0x5F]="dot",[0x7F]="ddot",[0x14]="check",[0x15]="breve",
  [0x13]="acute",[0x12]="grave"}
local function accent(a)
  local f=family(a.fam)
  local name=ACCENT[a.char]
  if f.map==OML and a.char==0x7E then name="vec"
  elseif f.map==OMX then name=a.char>=0x62 and a.char<=0x64 and "hat" or a.char>=0x65 and a.char<=0x67 and "tilde"
  elseif f.ot1 then name=OLD[a.char] end
  if not name then error("accent",0) end
  return name
end
local function delimiter(d)
  if not d or ((d.small_char or 0)==0 and (d.large_char or 0)==0) then return "." end
  if (d.small_char or 0)~=0 then return character(d.small_char,d.small_fam) end
  return character(d.large_char,d.large_fam)
end
-- A space written by the author, in em. Negative ones only move signs together.
local function space(w)
  local s=""
  if w>0.8 then
    local whole=math.min(8,math.floor(w+0.2))
    s,w=string.rep("\\quad ",whole),w-whole
  end
  if w>0.4 then s=s.."\\enspace " elseif w>0.25 then s=s.."\\;" elseif w>0.2 then s=s.."\\:" elseif w>0.1 then s=s.."\\," end
  return s
end
-- display: the style TeX is in. usual: the style PowerPoint would use here.
local function format_list(head,depth,display,usual)
  depth,display,usual=(depth or 0)+1,display or false,usual or false
  if depth>40 then error("depth",0) end
  local s,open={},{}
  local paint=painter(s)
  local raised
  local function child(n,shown,plain)
    if not n then return "" end
    local t=node.type(n.id)
    if t=="math_char" or t=="math_text_char" then
      local part={}
      local paint=painter(part)
      paint(ink(n))
      part[#part+1]=character(n.char,n.fam)
      paint()
      return table.concat(part)
    end
    if t=="sub_box" then return n.head and content(n.head) or "" end
    if t=="sub_mlist" then return format_list(n.head,depth,shown,plain) end
    return format_list(n,depth,shown,plain)
  end
  local function braces(n) return "{"..child(n,false).."}" end
  local function scripts(n,body)
    if n.sub then body=body.."_"..braces(n.sub) end
    if n.sup then body=body.."^"..braces(n.sup) end
    return body
  end
  for n in node.traverse(head) do
    local t=node.type(n.id)
    if t=="noad" or t=="radical" or t=="accent" or t=="fraction" then
      local core=not n.sub and not n.sup and n.nucleus
      core=core and (node.type(core.id)=="math_char" or node.type(core.id)=="math_text_char") and ink(core)
      paint(core or ink(n))
    elseif t=="math_char" or t=="math_text_char" then paint(ink(n))
    -- A formula opens and closes its brackets outside of any colour.
    elseif t=="fence" or t=="sub_mlist" or t=="sub_box" or t=="choice" or t=="whatsit" then paint() end
    if t=="math_char" or t=="math_text_char" then
      s[#s+1]=character(n.char,n.fam)
    elseif t=="noad" then
      local body=child(n.nucleus,display,usual)
      local box=n.nucleus and node.type(n.nucleus.id)=="sub_box" and n.nucleus.head
      if raised and raised==#s and box and body:match("^\\sqrt{") then
        -- \root of plain TeX puts the degree in a raised box of its own.
        body="\\sqrt["..table.remove(s).."]"..body:sub(6)
      end
      raised=box and box.shift~=0 and #s+1 or nil
      if n.subtype>=1 and n.subtype<=3 then
        local limits=n.subtype==2 or n.subtype==1 and display
        local name=body:gsub("\\mathrm{(%a)}","%1")
        if name:match("^%a+$") then
          body=(limits and "\\operatorname*{" or "\\operatorname{")..name.."}"
        elseif limits and (n.sub or n.sup) then body=body.."\\limits"
        elseif n.subtype==3 and display then body=body.."\\nolimits" end
        s[#s+1]=scripts(n,body)
      else
        if n.subtype==5 then body=({["|"]="∣",["‖"]="∥"})[body] or body end
        if n.subtype==10 then body="\\underline{"..body.."}"
        elseif n.subtype==11 then body="\\overline{"..body.."}"
        elseif (n.sup or n.sub) and utf8.len(body)~=1 then body="{"..body.."}" end
        s[#s+1]=scripts(n,body)
      end
    elseif t=="radical" then
      local degree=n.degree and child(n.degree,false) or ""
      s[#s+1]=scripts(n,"\\sqrt"..(degree~="" and "["..degree.."]" or "").."{"..child(n.nucleus,display,usual).."}")
    elseif t=="accent" then
      local body="{"..child(n.nucleus,display,usual).."}"
      if n.accent then body="\\"..accent(n.accent)..body end
      if n.bot_accent then
        local name=({[0x23DF]="underbrace",[0x332]="underline",[0x333]="underline"})[n.bot_accent.char]
        if not name then error("accent",0) end
        body="\\"..name..(n.accent and "{"..body.."}" or body)
      end
      if n.overlay_accent or not (n.accent or n.bot_accent) then error("accent",0) end
      s[#s+1]=scripts(n,body)
    elseif t=="fraction" then
      local left,right=delimiter(n.left),delimiter(n.right)
      local flat=n.width==0
      -- \tfrac in a display and \dfrac in a line of text.
      local frac=usual==display and "\\frac" or display and "\\dfrac" or "\\tfrac"
      local body="{"..child(n.num,false).."}{"..child(n.denom,false).."}"
      if flat then
        if left~="(" or right~=")" then error("stack",0) end
        s[#s+1]="\\binom"..body
      elseif left=="." and right=="." then s[#s+1]=frac..body
      else s[#s+1]="\\left"..left..frac..body.."\\right"..right end
    elseif t=="sub_mlist" then
      s[#s+1]=format_list(n.head,depth,display,usual)
    elseif t=="sub_box" then
      s[#s+1]=content(n.head)
    elseif t=="fence" then
      s[#s+1]=({[1]="\\left",[2]="\\middle",[3]="\\right"})[n.subtype]..delimiter(n.delim)
    elseif t=="style" then
      display=n.style=="display"
    elseif t=="choice" then
      s[#s+1]=format_list(display and n.display or n.text,depth,display,usual)
    elseif t=="glue" or t=="kern" and (n.subtype==1 or n.subtype==99) then
      local room=(t=="kern" and n.kern or n.width or 0)/65536
      -- Mathematical units are parts of an em, whatever the size.
      s[#s+1]=space((n.subtype==99 or t=="glue" and n.subtype==98) and room/18 or room/(pointsize>0 and pointsize or 10))
    elseif t=="whatsit" then
      s[#s+1]=tint(n,open)
    elseif t~="kern" and t~="penalty" and t~="boundary" then
      error(t,0)
    end
  end
  paint()
  return table.concat(s)..table.concat(open)
end
local function mark(data)
  local n=node.new("whatsit","pdf_literal")
  n.mode=1
  n.data=data
  return n
end
luatexbase.add_to_callback("pre_mlist_to_hlist_filter",function(head,style)
  local f=font.getfont(font.current())
  pointsize= f and f.size and f.size/65536*72/72.27 or 0
  shown=style=="display"
  for n in node.traverse(head) do
    -- Cells of an aligned display are text formulas that begin with \displaystyle.
    local t=node.type(n.id)
    if t=="style" then shown=n.style=="display" break end
    if t~="noad" or n.nucleus or n.sub or n.sup then break end
  end
  letters={}
  base=inks and tex.getattribute(inks)
  shade=base
  local ok,expr=pcall(format_list,head,0,style=="display",shown)
  if not ok then texio.write_nl("log","saiku-pptx: formula kept as text ("..tostring(expr)..")") end
  current=ok and expr or ""
  shown=(shown and " /Display 1" or "")..((letters[1] or 0)>(letters[2] or 0) and " /Sans 1" or "")
  if #current>4096 or current:find("\1",1,true) then current="" end
  return head
end,"saiku.pptx.capture")
luatexbase.add_to_callback("post_mlist_to_hlist_filter", function(head)
  local expr=current
  current=nil
  if not expr or not head or expr=="" then return head end
  local text=expr:gsub(".",function(c) return string.format("%02X",string.byte(c)) end)
  local _,height,depth=node.dimensions(head)
  if height+depth>0 then shown=shown..string.format(" /Above %.4f",height/(height+depth)) end
  local start=mark("/SAIKUMath << /Pts "..string.format("%.5f",pointsize)..shown.." /Text <"..text.."> >> BDC")
  if base then node.set_attribute(start,INK,base) end
  head=node.insert_before(head,head,start)
  node.insert_after(head,node.tail(head),mark("EMC"))
  return head
end,"saiku.pptx.group")
