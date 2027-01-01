"""Static markup/script linkage checks; not a browser rendering test."""
import re,unittest
from html.parser import HTMLParser
from pathlib import Path
BASE=Path(__file__).resolve().parent
class Parser(HTMLParser):
 def __init__(self):super().__init__();self.ids=[];self.tabs=[]
 def handle_starttag(self,tag,attrs):
    a=dict(attrs)
    if "id" in a:self.ids.append(a["id"])
    if "data-tab" in a:self.tabs.append(a["data-tab"])
class StaticTest(unittest.TestCase):
 def test_ui_ids_are_unique_and_linked(self):
    parsed=Parser();parsed.feed((BASE/"index.html").read_text())
    self.assertEqual(len(parsed.ids),len(set(parsed.ids)))
    for name in ["app.js","conversation.js"]:
        source=(BASE/name).read_text()
        ids=re.findall(r'\$\("([A-Za-z0-9_-]+)"\)',source)
        self.assertEqual(set(ids)-set(parsed.ids),set(),name)
    self.assertEqual(set(parsed.tabs),{"overview","inbox","followups","agent","integration","audit"})
    for name in parsed.tabs:self.assertIn("pane-"+name,parsed.ids)
if __name__=="__main__":unittest.main()
