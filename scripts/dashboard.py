"""Regenerate dashboard and reference values from the Part 1 training CSV."""
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

rows = list(csv.DictReader(Path("data/churn_v1.csv").open(encoding="utf-8-sig")))
numeric = ("tenure_months", "monthly_charges", "support_calls")
baseline = {"rows": len(rows), "means": {}, "shares": {}}
for key in numeric:
    baseline["means"][key] = mean(float(row[key]) for row in rows)
for key in ("contract", "internet_service"):
    counts = Counter(row[key] for row in rows)
    baseline["shares"][key] = {v: n/len(rows) for v, n in sorted(counts.items())}

panels = []


def panel(title, unit, queries):
    i = len(panels)
    panels.append(dict(id=i+1, title=title, type="timeseries",
                       gridPos=dict(x=i%2*12, y=i//2*8, w=12, h=8),
                       datasource={"type": "prometheus", "uid": "prometheus"},
                       fieldConfig={"defaults": {"unit": unit}, "overrides": []},
                       targets=[dict(refId=chr(65+j), expr=q, legendFormat=name)
                                for j, (name, q) in enumerate(queries.items())]))


def quantiles(metric, values):
    return {f"p{v}": f"histogram_quantile({v/100},sum by(le)(rate({metric}_bucket[5m])))" for v in values}


traffic = "sum(rate(agent_requests_total[5m]))"
errors = 'sum(rate(agent_requests_total{status="error"}[5m]))'
panel("Chat throughput", "reqps", {"requests": traffic})
panel("Chat failure rate · 5m", "percentunit", {"failed": errors+"/"+traffic})
panel("Chat latency", "s", quantiles("agent_request_latency_seconds", [50, 95, 99]))
panel("LLM latency", "s", quantiles("llm_request_latency_seconds", [95]))
pods = '{namespace="default",pod=~"(agent|churn-api|llm)-.+",container!="",container!="POD"}'
panel("CPU per pod", "cores", {"{{pod}}": "sum by(pod)(rate(container_cpu_usage_seconds_total"+pods+"[5m]))"})
panel("Working memory per pod", "bytes", {"{{pod}}": "sum by(pod)(container_memory_working_set_bytes"+pods+")"})
panel("Token throughput", "short", {"{{model}} · {{direction}} /s": "sum by(model,direction)(rate(llm_tokens_total[5m]))"})
panel("Tokens per chat", "short", {"{{direction}}": "sum by(direction)(rate(llm_tokens_total[5m]))/"+traffic})
panel("Tool calls · 5m", "short", {"{{tool}} · {{status}}": "sum by(tool,status)(increase(tool_calls_total[5m]))"})
panel("Blocked chats · 5m", "short", {"{{reason}}": "sum by(reason)(increase(guardrail_blocks_total[5m]))"})
bad = 'sum(increase(agent_requests_total{status="error"}[30d]))/sum(increase(agent_requests_total[30d]))'
panel("Success SLO · rolling 30d", "percentunit", {"success": "1-"+bad, "goal": "vector(0.99)"})
panel("Error budget remaining · 30d", "percentunit", {"remaining": "1-("+bad+")/0.01"})
cost = '(sum(rate(llm_tokens_total{direction="in"}[5m]))*0.15+sum(rate(llm_tokens_total{direction="out"}[5m]))*0.60)/1000000'
panel("Token scenario · USD per 1,000 chats", "currencyUSD", {"projected": cost+"*1000/"+traffic})
panel("Token scenario · USD per hour", "currencyUSD", {"projected": cost+"*3600"})
for key, ref in baseline["means"].items():
    expr = 'sum(rate(churn_input_feature_%s{feature="'+key+'"}[5m]))'
    panel("Mean · "+key, "short", {"live": expr%"sum"+"/"+expr%"count", "training": f"vector({ref})"})
panel("Predicted churn distribution", "percentunit", quantiles("churn_prediction", [50, 95]))
for key, shares in baseline["shares"].items():
    queries = {}
    for val, share in shares.items():
        metric = 'churn_input_category_total{feature="'+key+'"'
        queries[val] = 'sum(rate('+metric+',value="'+val+'"}[5m]))/sum(rate('+metric+'}[5m]))'
        queries[val+" training"] = f"vector({share})"
    panel("Traffic mix · "+key, "percentunit", queries)

dashboard = dict(title="Churn agent | Operations and cost", uid="ai381-churn", schemaVersion=39,
                 refresh="10s", time={"from": "now-15m", "to": "now"}, panels=panels)
for path, obj in [("drift/baseline.json", baseline), ("dashboards/agent.json", dashboard)]:
    dest = Path("monitoring") / path
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(obj, indent=2)+"\n", encoding="utf8")
