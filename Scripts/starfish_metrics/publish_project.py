"""Upsert one private Project draft per UTC day using the Actions runner's gh CLI."""
import json
import os
import subprocess
import sys
from pathlib import Path

CORE = ["Day", "Requests", "Successes", "Failures", "Live calls", "Harness median ms",
        "Harness p95 ms", "Outbound MB", "Bandwidth hours"]
EXTENDED = ["Handler p95 ms", "SDK p95 ms", "Wrapper p95 ms", "Model p95 ms", "Model samples",
            "App request MB", "App response MB", "Claude request MB", "Claude response MB"]


def gql(query, **variables):
    proc = subprocess.run(["gh", "api", "graphql", "--input", "-"],
                          input=json.dumps({"query": query, "variables": variables}), text=True,
                          capture_output=True, check=False)
    if proc.returncode:
        # gh errors can contain IDs. Give actionable messages without echoing account data.
        raise SystemExit("GitHub Projects API call failed. Check the project owner, number, token scope, expiry and field limits.")
    result = json.loads(proc.stdout)
    if result.get("errors"):
        raise SystemExit("GitHub rejected the Project operation. Check access and field configuration.")
    return result["data"]


def upsert(report):
    project = gql("""query($login:String!, $number:Int!){user(login:$login){
      projectV2(number:$number){id public fields(first:100){nodes{
      ... on ProjectV2Field {id name dataType}
      ... on ProjectV2SingleSelectField {id name dataType}
      ... on ProjectV2IterationField {id name dataType}}}}}}""",
                  login=os.environ["PROJECT_OWNER"], number=int(os.environ["PROJECT_NUMBER"]))["user"]
    project = (project or {}).get("projectV2")
    if not project or project["public"]:
        raise SystemExit("Choose a private, personal GitHub Project accessible to the configured token.")
    pid = project["id"]
    fields = {f["name"]: f for f in project["fields"]["nodes"] if f and "name" in f}
    active = CORE + [f for f in EXTENDED if f in fields or
                     (report.get(f) is not None and (f != "Model samples" or report[f] > 0))]
    for name in active:
        typ = "DATE" if name == "Day" else "NUMBER"
        if name not in fields:
            data = gql("""mutation($p:ID!,$n:String!,$t:ProjectV2CustomFieldType!){
              createProjectV2Field(input:{projectId:$p,name:$n,dataType:$t}){
              projectV2Field{... on ProjectV2Field{id name dataType}}}}""", p=pid, n=name, t=typ)
            fields[name] = data["createProjectV2Field"]["projectV2Field"]
        if fields[name]["dataType"] != typ:
            raise SystemExit(f"The existing '{name}' field needs type {typ}.")
    title = "Starfish daily " + report["Day"] + " UTC"
    body = "Live deployment aggregates. Processing-time percentiles use successful requests with measured values.\n\n"
    body += "| Measurement | Value |\n| --- | --- |\n" + "\n".join(
        f"| {key} | {v if v is not None else 'unavailable'} |" for key, v in report.items())
    cursor = None
    matches = []
    while True:
        page = gql("""query($p:ID!,$c:String){node(id:$p){... on ProjectV2{
          items(first:100,after:$c){pageInfo{endCursor hasNextPage} nodes{id content{
          ... on DraftIssue{id title}}}}}}}""", p=pid, c=cursor)["node"]["items"]
        matches.extend(i for i in page["nodes"] if (i.get("content") or {}).get("title") == title)
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    if len(matches) > 1:
        raise SystemExit("More than one draft has this date. Keep one matching draft and rerun.")
    if matches:
        item = matches[0]["id"]
        gql("""mutation($d:ID!,$b:String!){updateProjectV2DraftIssue(input:{
            draftIssueId:$d,body:$b}){draftIssue{id}}}""", d=matches[0]["content"]["id"], b=body)
    else:
        item = gql("""mutation($p:ID!,$t:String!,$b:String!){
          addProjectV2DraftIssue(input:{projectId:$p,title:$t,body:$b}){projectItem{id}}}""",
                   p=pid, t=title, b=body)["addProjectV2DraftIssue"]["projectItem"]["id"]
    for name in active:
        variables = {"p": pid, "i": item, "f": fields[name]["id"]}
        value = report.get(name)
        if value is None:
            gql("""mutation($p:ID!,$i:ID!,$f:ID!){clearProjectV2ItemFieldValue(input:{
                projectId:$p,itemId:$i,fieldId:$f}){projectV2Item{id}}}""", **variables)
        else:
            typ = "date" if name == "Day" else "number"
            gql("""mutation($p:ID!,$i:ID!,$f:ID!,$v:ProjectV2FieldValue!){
                updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,
                value:$v}){projectV2Item{id}}}""", **variables, v={typ: value})
    print("Private daily Project item updated.")


if __name__ == "__main__":
    upsert(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))

