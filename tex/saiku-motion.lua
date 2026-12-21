-- Data-driven graphics and plain-text segmentation for saiku (MIT).
-- saiku v0.1.0 (2026-12-18)
saiku = saiku or {}
saiku.motion = {}
local motion = saiku.motion

local function split(s,sep)
  local t={}
  for x in (s..sep):gmatch("(.-)"..sep) do t[#t+1]=x:match("^%s*(.-)%s*$") end
  return t
end
local function number(x)
  local n=tonumber(x)
  assert(n and math.abs(n)<1e8,"Expected a finite number")
  return n
end

-- The axes use both endpoints of every interval. Only the marks move.
function motion.chart(id,opts,categories,series)
  local o={type="bar",by="series",duration="1.2",stagger=".35",start="with"}
  for k,v in opts:gmatch("(%w+)%s*=%s*([^,%s]+)") do o[k]=v end
  assert(o.type=="bar" or o.type=="line","Expected type=bar or line")
  assert(o.by=="series" or o.by=="category" or o.by=="point","Invalid build order")
  local labels,rows=split(categories,","),split(series,";")
  local n,m=#labels,#rows
  local lo,hi=0,0
  local marks={}
  for i,row in ipairs(rows) do
    local name,color,values=table.unpack(split(row,"/"))
    assert(values and color:match("^%x%x%x%x%x%x$"),"Expected name/RRGGBB/old:new,old:new,...")
    local data=split(values,",")
    assert(#data==n,"Category and value counts must match")
    rows[i]={name=name,color=color,data={}}
    for j,val in ipairs(data) do
      local a,b=table.unpack(split(val,":"))
      if not b then a,b=0,a end
      a,b=number(a),number(b)
      lo,hi=math.min(lo,a,b),math.max(hi,a,b)
      local rank=o.by=="category" and j or o.by=="point" and ((i-1)*n+j) or i
      local mark={rank=rank,t=string.format("c%ds%dp%d",id,i,j),a=a,b=b}
      rows[i].data[j]=mark
      marks[#marks+1]=mark
    end
  end
  if hi==lo then hi=1 end
  hi,lo=number(o.max or hi),number(o.min or lo)
  assert(hi>lo and hi>=0 and lo<=0,"Axis limits must include zero")
  local function emit(...) tex.sprint(string.format(...)) end
  table.sort(marks,function(a,b)return a.rank<b.rank end)
  local last=0
  for _,p in ipairs(marks) do
    local click=o.start=="click"
    emit([[\saikuvar[duration=%g,start=%s,delay=%g]{%s}{%g}{%g}]],number(o.duration),
      click and last~=p.rank and "click" or "with",click and 0 or (p.rank-1)*number(o.stagger),p.t,p.a,p.b)
    last=p.rank
  end
  local h,dx=230/(hi-lo),660/n
  emit([[\begin{tikzpicture}[x=\saikuunit,y=\saikuunit,font=\small] ]])
  for _,v in ipairs({lo,(hi+lo)/2,hi}) do
    emit([[\draw[gray!25] (0,%f)--(660,%f);\node[left] at (0,%f) {%g};]],h*v,h*v,h*v,v)
  end
  emit([[\draw[gray] (0,0)--(660,0);]])
  for j,label in ipairs(labels) do emit([[\node at (%f,%f) {%s};]],dx*(j-.5),h*lo-27,label) end
  for i,row in ipairs(rows) do
    local col=row.color
    emit([[\definecolor{seriescolor}{HTML}{%s}\node[seriescolor] at (%f,%f) {$\blacksquare$\enspace %s};]],col,(i-.5)*660/m,h*hi+30,row.name)
    for j,p in ipairs(row.data) do
      local w=dx*.73/m
      local x,y=dx*(j-.5),h*p.b
      if o.type=="bar" then
        x=x+(i-(m+1)/2)*w
        if y==0 then y=.01 end
        emit([[\draw[seriescolor,line width=%f\saikuunit,saiku fx={color=%s,pen=%f,segment={0;%f;0;%f-%f*%s}}] (%f,0)--(%f,%f);]],
          .89*w,col,.89*w,y/2,y/2,h,p.t,x,x,y)
      else
        if j>1 then
          local prev=row.data[j-1]
          local mid=(y+h*prev.b)/2
          emit([[\draw[seriescolor,line width=3\saikuunit,saiku fx={color=%s,pen=3,segment={%f;%f-%f*%s;%f;%f-%f*%s}}] (%f,%f)--(%f,%f);]],
            col,-dx/2,mid,h,prev.t,dx/2,mid,h,p.t,x-dx,h*prev.b,x,y)
        end
        emit([[\fill[seriescolor,saiku fx={bind-y=%f-%f*%s}] (%f,%f) circle(6);]],y,h,p.t,x,y)
      end
    end
  end
  emit([[\end{tikzpicture}]])
end

-- Load geometry only. Materials, textures and external references are ignored.
function motion.obj(name)
  assert(name:lower():match("%.obj$"),"Expected a Wavefront OBJ file")
  local file=assert(io.open(kpse.find_file(name,"tex") or name,"r"))
  local vertices,faces={},{}
  for line in file:lines() do
    local kind,rest=line:match("^%s*(%S+)%s+(.+)$")
    if kind=="v" then
      local x,y,z=rest:match("^(%S+)%s+(%S+)%s+(%S+)")
      vertices[#vertices+1]=string.format("%.7g/%.7g/%.7g",number(x),number(y),number(z))
    elseif kind=="f" then
      local indices={}
      for term in rest:gmatch("%S+") do
        if term:sub(1,1)=="#" then break end
        local i=number(term:match("^(%-?%d+)"))
        indices[#indices+1]=tostring(i<0 and #vertices+1+i or i)
      end
      faces[#faces+1]=table.concat(indices,"/")
    end
    assert(#vertices<=2048 and #faces<=2048,"Reduce mesh to 2048 vertices and faces")
  end
  file:close()
  token.set_macro("saikuobjvertices",table.concat(vertices,","))
  token.set_macro("saikuobjfaces",table.concat(faces,","))
end

