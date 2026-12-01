import unittest

from localcut.cutdiff import diff, resolve

A = {"src": "a", "in": 0.0, "out": 2.0, "label": "A"}
B = {"src": "b", "in": 5.0, "out": 9.0, "label": "B"}
C = {"src": "c", "in": 1.0, "out": 3.0, "label": "C", "subs": [[1.2, 2.0, "你好", "Hi"]]}
D = {"src": "d", "in": 0.0, "out": 1.0, "label": "D"}


def kinds(changes):
    return {c["label"]: c["kinds"] for c in changes}


class CutDiff(unittest.TestCase):
    def test_no_change(self):
        self.assertEqual(diff([A, B, C], [A, B, C]), [])

    def test_trim_edit_add_remove_move(self):
        C2 = {**C, "subs": [[1.2, 2.0, "你好！", "Hi!"]]}
        B2 = {**B, "out": 7.0}
        new = [C2, A, B2, D]                       # C moved to the front + subtitle edit, B trimmed, D added
        k = kinds(diff([A, B, C], new))
        self.assertEqual(k["C"], ["moved", "edited"])
        self.assertEqual(k["B"], ["trimmed"])
        self.assertEqual(k["D"], ["added"])
        self.assertNotIn("A", k)
        d2 = diff([A, B, C], [A, C])
        self.assertEqual(kinds(d2), {"B": ["removed"]})
        self.assertEqual(d2[0]["before_new_index"], 1)          # shown just before C

    def test_resolve_accept_all_and_reject_all(self):
        base = [A, B, C]
        new = [{**C, "out": 2.5}, A, D]
        ids = [c["id"] for c in diff(base, new)]
        self.assertEqual(resolve(base, new, []), new)
        self.assertEqual(resolve(base, new, ids), base)

    def test_resolve_partial(self):
        base = [A, B, C]
        new = [A, {**B, "out": 7.0}, D]           # B trimmed, C removed, D added
        ch = {c["label"]: c["id"] for c in diff(base, new)}
        out = resolve(base, new, [ch["C"]])        # keep the trim and the addition, bring C back
        self.assertEqual([s["label"] for s in out], ["A", "B", "C", "D"])   # C back in its old place
        self.assertEqual(out[1]["out"], 7.0)
        out = resolve(base, new, [ch["B"], ch["D"]])
        self.assertEqual([s["label"] for s in out], ["A", "B"])
        self.assertEqual(out[1]["out"], 9.0)

    def test_rejected_move_goes_back(self):
        base = [A, B, C, D]
        new = [D, A, B, C]
        ch = {c["label"]: c for c in diff(base, new)}
        self.assertEqual(ch["D"]["kinds"], ["moved"])
        self.assertEqual([s["label"] for s in resolve(base, new, [ch["D"]["id"]])], ["A", "B", "C", "D"])


if __name__ == "__main__":
    unittest.main()
