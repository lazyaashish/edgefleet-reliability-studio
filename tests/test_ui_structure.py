"""Source-level accessibility/semantic regression checks, not browser audit."""
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]/"docs"
VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}

class Tree(HTMLParser):
    def __init__(self,html):
        super().__init__(convert_charrefs=True)
        self.items=[];self.stack=[];self.feed(html)
    def handle_starttag(self,tag,attrs):
        n={"tag":tag,"attrs":dict(attrs),"ancestors":list(self.stack),"text":""}
        self.items.append(n)
        if tag not in VOID:self.stack.append(n)
    def handle_endtag(self,tag):
        if self.stack and self.stack[-1]["tag"]==tag:self.stack.pop()
        else:
            for i in range(len(self.stack)-1,-1,-1):
                if self.stack[i]["tag"]==tag:
                    del self.stack[i:];break
    def handle_data(self,data):
        for n in self.stack:n["text"]+=data

class UIStructureTests(unittest.TestCase):
    def setUp(self):
        self.tree=Tree((ROOT/"index.html").read_text())
        self.ids={n["attrs"].get("id"):n for n in self.tree.items if "id" in n["attrs"]}
    def test_tables_keyboard_scroll_and_headers(self):
        tables=[n for n in self.tree.items if n["tag"]=="table"]
        self.assertEqual(len(tables),11)
        for table in tables:
            with self.subTest(table=table["attrs"].get("id")):
                wrapper=table["ancestors"][-1]
                self.assertIn("table-wrap",wrapper["attrs"].get("class",""))
                self.assertEqual(wrapper["attrs"].get("tabindex"),"0")
                self.assertEqual(wrapper["attrs"].get("role"),"region")
                self.assertTrue(wrapper["attrs"].get("aria-label"))
                headers=[n for n in self.tree.items if n["tag"]=="th" and table in n["ancestors"]]
                self.assertTrue(headers)
                self.assertTrue(all(n["attrs"].get("scope")=="col" and n["text"].strip() for n in headers))
    def test_unique_ids_labelled_controls_and_skip_target(self):
        all_ids=[n["attrs"]["id"] for n in self.tree.items if "id" in n["attrs"]]
        self.assertEqual(len(all_ids),len(set(all_ids)))
        labels={n["attrs"].get("for") for n in self.tree.items if n["tag"]=="label" and n["text"].strip()}
        for n in self.tree.items:
            if n["tag"] in ("input","select"):
                label=next((a for a in n["ancestors"] if a["tag"]=="label" and a["text"].strip()),None)
                with self.subTest(control=n["attrs"]):
                    self.assertTrue(label or n["attrs"].get("id") in labels or n["attrs"].get("aria-label"))
            if n["tag"]=="button":
                self.assertTrue(n["text"].strip() or n["attrs"].get("aria-label"))
        skip=next(n for n in self.tree.items if "skip-link" in n["attrs"].get("class",""))
        target=self.ids[skip["attrs"]["href"][1:]]
        self.assertEqual(target["tag"],"main")
        self.assertEqual(target["attrs"].get("tabindex"),"-1")
    def test_walkthrough_links_target_focusable_evidence(self):
        nav=self.ids["walkthrough"]
        cards=[n for n in self.tree.items if n["tag"]=="a" and nav in n["ancestors"]]
        self.assertEqual(len(cards),4)
        for card in cards:
            target=self.ids[card["attrs"]["href"][1:]]
            self.assertEqual(target["attrs"].get("tabindex"),"-1")
            self.assertIn("story-card",card["attrs"].get("class",""))
            self.assertGreater(len(card["text"].strip()),20)
    def test_theme_text_contrast_tokens_and_reduced_motion(self):
        css=(ROOT/"style.css").read_text()
        tokens=dict(re.findall(r"--([\w-]+):(#(?:[0-9a-fA-F]{6}));",css.split("font-family",1)[0]))
        def luminance(color):
            rgb=[int(color[i:i+2],16)/255 for i in (1,3,5)]
            linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb]
            return sum(a*b for a,b in zip(linear,(.2126,.7152,.0722)))
        def contrast(a,b):
            hi,lo=sorted([luminance(a),luminance(b)],reverse=True)
            return (hi+.05)/(lo+.05)
        for text in ("ink","muted","mint","blue","amber","red"):
            for surface in ("bg","panel"):
                with self.subTest(text=text,surface=surface):
                    self.assertGreaterEqual(contrast(tokens[text],tokens[surface]),4.5)
        self.assertIn("prefers-reduced-motion:reduce",css)
        self.assertIn("focus-visible",css)
