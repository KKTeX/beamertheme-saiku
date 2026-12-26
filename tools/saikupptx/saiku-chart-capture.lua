-- Used only in a private temporary PDF: the coordinates behind each pgfplots plot.
local points,typed={},{}
local function pack(...)
  local cells={...}
  for i,v in ipairs(cells) do cells[i]=v:gsub("[%c%s,%%]",function(c) return string.format("%%%02X",c:byte()) end) end
  return table.concat(cells,",")
end
function saiku_pptx_chart_line(...)
  tex.sprint(-2,(table.concat({...},"\t"):gsub("[\r\n]"," ")))
end
function saiku_pptx_chart_clear() points={} end
function saiku_pptx_chart_point(x,y) points[#points+1]=pack(x,y) end
function saiku_pptx_chart_typed(plot,x,y)
  typed[plot]=typed[plot] or {}
  table.insert(typed[plot],pack(x,y))
end
function saiku_pptx_chart_points(plot)
  return table.concat(points," ").."\t"..table.concat(typed[plot] or {}," ")
end
function saiku_pptx_chart_series(number)
  local function text(v) return v and string.format("%.12g",v) or "" end
  for _,p in ipairs(pgfplots.gca.plothandlers[number+1].coords) do
    saiku_pptx_chart_point(text(p.x[1]),text(p.x[2]))
  end
end
