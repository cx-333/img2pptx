# Project instructions for all agents

Before converting or modifying a diagram, read `docs/agent-sop.md` and follow its topology, port, routing, render-review and delivery requirements. These requirements apply to CLI, MCP and direct agent-authored specs.

Do not equate successful generation, SSIM or gate=passed with engineering readiness. Review the actual rendered image against the source, edge by edge, and disclose unresolved issues. Use build_report.edge_routes and routing_issues to locate defects by edge ID. Fix spec and rebuild rather than editing only the rendered picture. Keep photos as separate image crops and diagram elements editable.

The older local skill's instruction to deliver immediately on passed must be interpreted together with this mandatory visual and semantic review. Fixtures and manually authored specs must not be reported as evidence of automatic vision accuracy.
