def passing_description:
  (.description // "")
  | test("^kritika: confidence [45]/5, (no findings|[0-9]+ finding\\(s\\)|((low|medium|high|critical) risk, )?skipped \\(patch unchanged since the last review\\))$");

[.[] | select(.context == "Kritika / Review" and .creator.id == 105906096)]
| first as $status
| if $status == null then
    {verdict: "missing", status: null}
  elif $status.state == "pending" then
    {verdict: "pending", status: $status}
  elif $status.state == "success" and ($status | passing_description) then
    {verdict: "success", status: $status}
  else
    {verdict: "failure", status: $status}
  end
