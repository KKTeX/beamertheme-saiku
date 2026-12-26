-- Used only in a private temporary PDF for --editable. After TeX has set a
-- table its rows and cells are still marked in the node list. Name them, and
-- leave the rectangle of each cell as a clip that nothing is drawn through.
local HLIST,VLIST=node.id("hlist"),node.id("vlist")
local GLUE,KERN,RULE,PENALTY=node.id("glue"),node.id("kern"),node.id("rule"),node.id("penalty")
local ROW,CELL=4,5
local total=0
local function literal(mode,data)
  local n=node.new("whatsit","pdf_literal")
  n.mode=mode n.data=data
  return n
end
local function bp(v) return string.format("%.4f",v/65781.76) end
local function rows(first)
  -- Neighbouring rows with the rules and spaces around them
  local list,last={},nil
  local n=first
  while n do
    if n.id==HLIST and n.subtype==ROW then list[#list+1]=n last=n
    elseif n.id==RULE then last=n
    elseif n.id~=GLUE and n.id~=KERN and n.id~=PENALTY and not (n.id==HLIST and not n.head)
      and node.type(n.id)~="whatsit" then break end
    n=n.next
  end
  return list,last
end
local function cells(row)
  local list={}
  for n in node.traverse(row.head) do
    if (n.id==HLIST or n.id==VLIST) and n.subtype==CELL then list[#list+1]=n end
  end
  return list
end
local function mark(row,r)
  local list=cells(row)
  local c=1
  while c<=#list do
    local cell=list[c]
    local width,span=cell.width,1
    if cell.head and cell.id==HLIST then
      -- \multicolumn sticks out of its first column over empty ones.
      local real=node.dimensions(cell.glue_set,cell.glue_sign,cell.glue_order,cell.head)
      while width<real-6000 and list[c+span] and not list[c+span].head do
        width=width+list[c+span].width span=span+1
      end
    end
    if cell.id==HLIST then
      local open=literal(1,string.format("/SAIKUCell-%d-%d-%d-%d BMC",total,r,c-1,span))
      local area=literal(0,"q 0 "..bp(-cell.depth).." "..bp(width).." "..bp(cell.height+cell.depth).." re W n Q")
      open.next=area
      area.next=cell.head
      if cell.head then cell.head.prev=area end
      area.prev=open
      cell.head=open
      node.insert_after(open,node.tail(open),literal(1,"EMC"))
    end
    c=c+span
  end
end
local function scan(box)
  local n=box.head
  while n do
    if box.id==VLIST and (n.id==RULE or n.id==HLIST and n.subtype==ROW) then
      local list,last=rows(n)
      local wide=0
      for _,row in ipairs(list) do wide=math.max(wide,#cells(row)) end
      if #list>1 and wide>1 then
        total=total+1
        for r,row in ipairs(list) do mark(row,r-1) end
        box.head=node.insert_before(box.head,n,literal(1,"/SAIKUTable-"..total.." BMC"))
        node.insert_after(box.head,last,literal(1,"EMC"))
        n=last.next
      end
    end
    if n and (n.id==HLIST or n.id==VLIST) and n.head then scan(n) end
    n=n and n.next
  end
end
function saiku_pptx_tables(number)
  local box=tex.box[number]
  if not box then return end
  total=0
  scan(box)
end
