"""T06. Strict wire-format and graph tests, no filesystem access by the parser."""

import json
from pathlib import Path
import unittest

from carrypage.errors import CarryError
from carrypage.manifest import check_id, check_path, loads, parse, validate

ROOT = Path(__file__).resolve().parents[1]


def example(name="missing"):
    return json.loads((ROOT / "examples" / name / "manifest.json").read_bytes())


class ManifestTests(unittest.TestCase):
    def reject(self, value, code="INVALID_MANIFEST", function=parse):
        with self.assertRaises(CarryError) as caught:
            function(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.assertEqual(caught.exception.code, code)

    def test_all_scenarios_and_schema_references(self):
        schema = loads((ROOT / "schemas/manifest.schema.json").read_bytes())
        self.assertEqual(schema["properties"]["format"]["const"], "carrypage/1.0")
        for name in ("missing", "copy", "reference"):
            doc = example(name)
            validate(doc)
            self.assertEqual(doc, parse(json.dumps(doc).encode()))
            self.assertLessEqual(set(schema["required"]), doc.keys())
            self.assertLessEqual(doc.keys(), schema["properties"].keys())

        def check_refs(obj):
            if isinstance(obj, dict):
                if "$ref" in obj:
                    self.assertTrue(obj["$ref"].startswith("#/$defs/"))
                    self.assertIn(obj["$ref"].split("/")[-1], schema["$defs"])
                for item in obj.values():
                    check_refs(item)
            elif isinstance(obj, list):
                for item in obj:
                    check_refs(item)
        check_refs(schema)

    def test_strict_wire_format_including_extensions(self):
        for raw in (b'{"k":1,"k":2}', br'{"x":{"a":1,"\u0061":2}}',
                    b'\xff', b'\xef\xbb\xbf{}', b'{}{}', b'[]', b'null', b'{"k":1,}',
                    br'{"\udfff":42}', br'{"x":"\ud800"}', b'{"k":NaN}', b'{"k":1e400}',
                    b'{"k":Infinity}', b'{"k":-Infinity}'):
            with self.subTest(raw=raw):
                self.reject(raw, function=loads)
        doc = example()
        doc["extensions"] = {"grant": {"allow": True}, "ignored": [None, -1.5, "😄"]}
        self.assertEqual(doc, parse(json.dumps(doc).encode()))
        self.reject(dict(doc, extensions=[]))
        self.reject(dict(doc, required_extensions=["allow"]), "UNSUPPORTED_FORMAT")
        self.reject(dict(doc, format="carrypage/2.0"), "UNSUPPORTED_FORMAT")
        self.reject(dict(doc, action="upload"))

    def test_json_size_depth_and_numbers(self):
        self.assertEqual(loads(b"{}".ljust(1 << 20)), {})
        self.reject(b"{}".ljust((1 << 20) + 1), "LIMIT_EXCEEDED", loads)
        self.reject(b'{"key":' + b"1" * 129 + b"}", "LIMIT_EXCEEDED", loads)

        def nested(n):
            return b'{"x":' + b"[" * n + b"0" + b"]" * n + b"}"
        loads(nested(31))
        for n in (32, 4096):
            self.reject(nested(n), "LIMIT_EXCEEDED", loads)
        doc = example()
        doc["state"]["goal"] = "x" * (1 << 20)
        with self.assertRaises(CarryError) as caught:
            validate(doc)
        self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")

    def test_strict_fields_types_and_text(self):
        base = example()
        for key in base:
            self.reject({k: v for k, v in base.items() if k != key})
        self.reject(dict(base, parent=base["revision"]))
        for key, value in (("goal", " \t "), ("goal", "\x1b[1m"), ("goal", "\u202e"),
                           ("done", {}), ("decisions", [None]), ("constraints", [1]),
                           ("tasks", ["task"]), ("coverage", "verified"), ("action", "export")):
            self.reject(dict(base, state={**base["state"], key: value}))
        for bad in ("", "-id", "a/b", "A" * 65, "LPT1", "NuL", "con", "PRN", 0, {}):
            with self.assertRaises(CarryError):
                check_id(bad)
        check_id("A" * 64)
        for seq in (base["resources"], base["state"]["tasks"], base["state"]["decisions"]):
            seq.append(seq[0])
            self.reject(base)
            seq.pop()

    def test_decision_graph(self):
        doc = example()
        decisions = doc["state"]["decisions"]
        one = decisions[0]
        for key, bad in (("supersedes", "absent"), ("conflicts", ["metric"]),
                         ("conflicts", ["absent"]), ("status", "certain"), ("source", "")):
            decisions[0] = {**one, key: bad}
            self.reject(doc)
        decisions[:] = [dict(one, id=f"d{i}", supersedes=f"d{i+1}") for i in range(1023)]
        decisions.append(dict(one, id="d1023"))
        validate(doc)
        decisions[-1]["supersedes"] = "d0"
        self.reject(doc)
        decisions[-1]["supersedes"] = "d1023"
        self.reject(doc)

    def test_task_dependencies_and_total_links(self):
        doc = example()
        tasks = doc["state"]["tasks"]
        orig = tasks[0]
        for key, bad in (("requires", ["unknown"]), ("requires", ["weekly", "weekly"]),
                         ("decisions", ["unknown"]), ("capabilities", [{}]),
                         ("requires", None), ("capabilities", "script")):
            tasks[0] = {**orig, key: bad}
            self.reject(doc)
        caps = [f"cap{i}" for i in range(1024)]
        tasks[:] = [dict(orig, id=f"t{i}", capabilities=caps) for i in range(4)]
        validate(doc)
        tasks[0]["decisions"] = ["metric"]
        self.reject(doc, "LIMIT_EXCEEDED")
        doc["state"]["tasks"] = []
        doc["resources"] = [dict(doc["resources"][0], id=f"r{i}") for i in range(1025)]
        self.reject(doc, "LIMIT_EXCEEDED")

    def test_disjoint_modes_and_resource_limits(self):
        doc = example("copy")
        item = doc["resources"][0]
        for key, bad in (("bytes", True), ("bytes", 57.0), ("bytes", -1), ("version", ""),
                         ("sha256", "A" * 64), ("sha256", "0" * 63), ("media_type", "csv"),
                         ("mode", "missing"), ("mode", "reference"), ("mode", "fetch"),
                         ("ref", "not/allowed")):
            self.reject(dict(doc, resources=[{**item, key: bad}]))
        for ref in ("https://host/data", "../data", "/root", "reports//key", "file:secret"):
            refdoc = example("reference")
            refdoc["resources"][0]["ref"] = ref
            self.reject(refdoc, "UNSAFE_PATH")
        item["bytes"] = 1 << 30
        validate(doc)
        doc["resources"].append(dict(example("reference")["resources"][0], id="another"))
        self.reject(doc, "LIMIT_EXCEEDED")

    def test_unsafe_paths_and_aliases(self):
        for path in ("/etc/a", "assets/../../outside", "a/b", "assets/nul.txt",
                     "assets/AUx", "assets/com1", "assets/sub/CON.txt", "assets/seq.",
                     "assets/x:stream", "assets/.env", "assets/dir//x", "assets//", "assets/",
                     "assets/a\n", "assets/D:/other", r"assets\a", "assets/..", "assets/a ",
                     "assets/PROGRA~1", "assets/%2e%2e", "assets/" + "a" * 65):
            with self.subTest(path=path), self.assertRaises(CarryError) as caught:
                check_path(path)
            self.assertEqual(caught.exception.code, "UNSAFE_PATH")
        check_path("assets/a-1/v2_1.csv")
        doc = example("copy")
        item = doc["resources"][0]
        for first, second in (("a", "A"), ("a", "a/data"), ("x/a", "X/b"), ("x", "x")):
            a = dict(item, path="assets/" + first)
            b = dict(item, path="assets/" + second, id="another")
            for records in ([a, b], [b, a]):
                self.reject(dict(doc, resources=records), "UNSAFE_PATH")


if __name__ == "__main__":
    unittest.main()
