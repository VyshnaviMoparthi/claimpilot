# ClaimPilot agent graph

Generated with `build_graph().get_graph().draw_mermaid()`. Dotted lines are supervisor decisions (parallel `Send`).

```mermaid
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	supervisor(supervisor)
	coverage(coverage)
	fraud(fraud)
	estimate(estimate)
	decide(decide)
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	coverage --> supervisor;
	estimate --> supervisor;
	fraud --> supervisor;
	intake --> supervisor;
	supervisor -.-> coverage;
	supervisor -.-> decide;
	supervisor -.-> estimate;
	supervisor -.-> fraud;
	decide --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc

```
