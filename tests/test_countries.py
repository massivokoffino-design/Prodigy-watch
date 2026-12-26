"""The country ranks are worked out in the browser: check them against the site's own code."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_country_ranks(tmp_path):
    page = (ROOT / "pipeline" / "template.html").read_text()
    code = page[page.index("const monthKey="):page.index("let nat='', N=null")]
    # born, months since 1970 of each point, rating (minus: inactive), world rank
    raw = [["a", "A", "", "M", 1, 14000, 1, [600, 2080, 50, 6, 2200, 20]],
           ["b", "B", "", "F", 1, 14100, 2, [604, 2100, 30, 3, 2050, 40]],
           ["c", "C", "g", "M", 0, 14050, 3, [607, -2300, 10]]]
    js = "const latest={generated:''};" + code + f"""
      const N={{code:'NOR',months:[600,604,606,607],players:natParse({json.dumps(raw)})}};
      const M=natMonth(N,false,monthKey(607)); const G=natMonth(N,true,monthKey(604));
      console.log(JSON.stringify([M.open.map(r=>[r.fide_id,r.rank,r.d_month]),M.girls.map(r=>r.rank),G.open.map(r=>[r.fide_id,r.rank,r.world]),
        natAbove(N,false,false,607,'b').map(r=>[r[0],r[2]]),N.players[2].title]))"""
    f = tmp_path / "t.js"
    f.write_text(js)
    got = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)
    # b was younger with 2050 than a with 2200 and c with 2300, so only a's 2080 is ahead;
    # b's own 2100 does not count, and c is inactive and not on the list
    assert got == [[["b", 2, "new"]], [1], [["b", 1, 30]], [["A", 2080]], "GM"]
