-- Used only in a private temporary PDF for --editable. Numbers, fractions
-- and scripts still have a tree here. After shipout they are just glyphs.
local current, pointsize
local function format_list(head,depth)
  depth=(depth or 0)+1
  if depth>40 then error("depth") end
  local s={}
  local function child(n)
    if not n then return "" end
    return format_list(n, depth)
  end
  local function braces(n) return "{"..child(n).."}" end
  for n in node.traverse(head) do
    local t=node.type(n.id)
    if t=="math_char" or t=="math_text_char" then
      if n.char<32 then error("encoded font") end
      s[#s+1]=utf8.char(n.char)
    elseif t=="noad" or t=="radical" or t=="accent" then
      local body=child(n.nucleus)
      if t=="radical" then
        body="\\sqrt"..(n.degree and "["..child(n.degree).."]" or "").."{"..body.."}"
      elseif t=="accent" then
        local a=({[0x302]="hat",[0x304]="bar",[0x20d7]="vec",[0x307]="dot",[0x308]="ddot"})[n.accent.char]
        if not a then error("accent") end
        body="\\"..a.."{"..body.."}"
      end
      if n.sup or n.sub then
        if utf8.len(body)>1 then body="{"..body.."}" end
        if n.sub then body=body.."_"..braces(n.sub) end
        if n.sup then body=body.."^"..braces(n.sup) end
      end
      s[#s+1]=body
    elseif t=="fraction" then
      if n.left or n.right then error("delimited fraction") end
      s[#s+1]="\\frac"..braces(n.num)..braces(n.denom)
    elseif t=="sub_mlist" then
      s[#s+1]=child(n.head)
    elseif t=="fence" then
      local ch=n.delim.small_char
      if ch<32 then error("delimiter") end
      s[#s+1]=utf8.char(ch)
    elseif t~="style" and t~="glue" and t~="kern" and t~="penalty" and t~="boundary" then
      error(t)
    end
  end
  return table.concat(s)
end
local function mark(data)
  local n=node.new("whatsit","pdf_literal")
  n.mode=1
  n.data=data
  return n
end
luatexbase.add_to_callback("pre_mlist_to_hlist_filter",function(head)
  local ok,expr=pcall(format_list,head)
  current=ok and expr or nil
  local f=font.getfont(font.current())
  pointsize= f and f.size and f.size/65536*72/72.27 or 0
  return head
end,"saiku.pptx.capture")
luatexbase.add_to_callback("post_mlist_to_hlist_filter", function(head)
  local expr=current
  current=nil
  if not expr or not head or expr=="" or #expr>4096 then return head end
  local text=expr:gsub(".",function(c) return string.format("%02X",string.byte(c)) end)
  head=node.insert_before(head,head,mark("/SAIKUMath << /Pts "..string.format("%.5f",pointsize).." /Text <"..text.."> >> BDC"))
  node.insert_after(head,node.tail(head),mark("EMC"))
  return head
end,"saiku.pptx.group")
