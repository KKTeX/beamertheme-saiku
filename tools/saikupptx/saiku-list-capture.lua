-- Used only in a private temporary PDF for --editable. TeX knows where a
-- paragraph ends and which item it belongs to; the page only shows lines.
-- Name both for every line, and the box that holds the label of an item. A word
-- in a frame is set in a box of its own, which stands in the line of its sentence.
-- So every run of letters also names its box and the box with letters around that.
local HLIST,VLIST=node.id("hlist"),node.id("vlist")
local GLYPH,DISC,GLUE,WHATSIT=node.id("glyph"),node.id("disc"),node.id("glue"),node.id("whatsit")
local QUIET={[DISC]=true,[GLUE]=true,[node.id("kern")]=true,[node.id("penalty")]=true,[node.id("math")]=true}
local LITERAL,STACK=node.subtype("pdf_literal"),node.subtype("pdf_colorstack")
local LINE,FILL=1,nil
for number,name in pairs(node.subtypes("glue")) do if name=="parfillskip" then FILL=number end end
local ITEM=luatexbase.registernumber("l__saiku_item_attr")
local BREAK=luatexbase.new_whatsit and luatexbase.new_whatsit("saiku.pptx.break")
local numbers,items,pars,boxes
local function literal(data)
  local n=node.new("whatsit","pdf_literal")
  n.mode=1 n.data=data
  return n
end
-- Items count from 1 on every page. The attribute holds 16 times the number plus the level.
local function place(value)
  if not value or value<16 then return "0-0" end
  local number=value//16
  if not numbers[number] then items=items+1 numbers[number]=items end
  return numbers[number].."-"..value%16
end
-- The last line of a paragraph ends with \parfillskip. In ragged and centred
-- text, \\ ends one as well. There the hook has left a mark.
local function ended(head)
  local n,fill=node.slide(head),false
  while n and (n.id==GLUE or n.id==WHATSIT or QUIET[n.id]) do
    if n.id==WHATSIT and n.user_id==BREAK then return "break" end
    if n.id==GLUE and n.subtype==FILL then fill=true end
    n=n.prev
  end
  return fill and "end"
end
-- LuaTeX-ja puts a bracket or a full stop into a box. It is a letter of the line like any other.
local function letter(box)
  local count=0
  for n in node.traverse(box.head) do
    if n.id==GLYPH then count=count+1 elseif not QUIET[n.id] then return false end
  end
  return count==1
end
local function lettered(box)
  for n in node.traverse(box.head) do
    if n.id==GLYPH or n.id==DISC or (n.id==HLIST and n.head and letter(n)) then return true end
  end
end
local scan
local function line(box,par,row,around,mine)
  -- Marks must nest, so a run of letters ends at anything that may carry a mark.
  local n,first,last=box.head,nil,nil
  if not mine then
    mine=around
    if lettered(box) then boxes=boxes+1 mine=boxes end
  end
  local where
  local function close()
    if first then
      box.head=node.insert_before(box.head,first,literal(table.concat({"/SAIKUText",par,row,where,mine,around},"-").." BMC"))
      node.insert_after(box.head,last,literal("EMC"))
    end
    first,last=nil,nil
  end
  while n do
    local id,follow=n.id,n.next
    if id==GLYPH or id==DISC then
      local here=place(node.get_attribute(n,ITEM))
      if first and here~=where then close() end
      where=here
      first=first or n last=n
    elseif id==WHATSIT and n.subtype==LITERAL then
      close()
      local value=n.data:match("^/SAIKULabel%-(%d+) BMC")
      if value then n.data="/SAIKULabel-"..place(tonumber(value)).." BMC" end
    elseif not QUIET[id] and not (id==WHATSIT and n.subtype==STACK) then
      close()
      if id==HLIST and n.head and letter(n) then line(n,par,row,around,mine)
      elseif (id==HLIST or id==VLIST) and n.head then scan(n,par,row,mine) end
    end
    n=follow
  end
  close()
end
function scan(box,par,row,around)
  if box.id==HLIST then return line(box,par,row,around) end
  local open,part=nil,0
  for n in node.traverse(box.head) do
    if n.id==HLIST and n.subtype==LINE and n.head then
      if not open then pars=pars+1 open=pars part=0 end
      line(n,open,part,around)
      local kind=ended(n.head)
      if kind=="end" then open=nil elseif kind then part=part+1 end
    elseif (n.id==HLIST or n.id==VLIST) and n.head then
      scan(n,par,row,around)
    end
  end
end
-- Lua cannot read a literal that TeX has made, so this one comes from here.
function saiku_pptx_label(value) node.write(literal("/SAIKULabel-"..value.." BMC")) end
function saiku_pptx_break()
  local n=node.new("whatsit","user_defined")
  n.user_id=BREAK n.type=100 n.value=0
  node.write(n)
end
function saiku_pptx_lines(number)
  local box=tex.box[number]
  if not box or not box.head then return end
  numbers,items,pars,boxes={},0,0,0
  scan(box,0,0,0)
end
