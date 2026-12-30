# Plan: kubernetes-demo

Four small tasks that show the factory working in pods: two independent ones, one stacked on the first, and one that
cannot pass.

```yaml
- id: kubernetes-demo-t01
  goal: "Add mathkit.ops.add(a, b)"
  spec_refs: []
  depends_on: []
  non_goals: ["Anything else"]
  acceptance: ["mathkit/ops.py has add(a, b) returning the sum, with a unittest in tests/test_add.py"]
  verification: ["python3 -m unittest -q tests.test_add"]
  risk: low
- id: kubernetes-demo-t02
  goal: "Add mathkit.ops.double(n), built on add"
  spec_refs: []
  depends_on: [kubernetes-demo-t01]
  non_goals: ["Anything else"]
  acceptance: ["mathkit/ops.py has double(n) that calls add(n, n), with a unittest in tests/test_double.py"]
  verification: ["python3 -m unittest -q tests.test_double"]
  risk: low
- id: kubernetes-demo-t03
  goal: "Add mathkit.text.initials(name)"
  spec_refs: []
  depends_on: []
  non_goals: ["Anything else"]
  acceptance: ["mathkit/text.py has initials(name) returning the upper-case first letter of each word, with a unittest in tests/test_initials.py"]
  verification: ["python3 -m unittest -q tests.test_initials"]
  risk: low
- id: kubernetes-demo-t04
  goal: "Add a NOTES.md with one sentence about mathkit. This task is meant to fail: its verification cannot pass"
  spec_refs: []
  depends_on: []
  non_goals: ["Anything else"]
  acceptance: ["NOTES.md exists"]
  verification: ["test -f NOTES.md && test -f /nonexistent/never"]
  risk: low
```
