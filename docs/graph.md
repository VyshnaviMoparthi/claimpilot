# ClaimPilot agent graph

Generated with `build_graph().get_graph().draw_mermaid()`. Dotted lines are conditional routes (supervisor fan-out, review vs straight-through).

```mermaid
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	supervisor(supervisor)
	coverage(coverage)
	fraud(fraud)
	estimate(estimate)
	decide(decide)
	human_review(human_review)
	letter(letter)
	finalize(finalize)
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	coverage --> supervisor;
	decide -.-> human_review;
	decide -.-> letter;
	estimate --> supervisor;
	fraud --> supervisor;
	human_review --> letter;
	intake --> supervisor;
	letter --> finalize;
	supervisor -.-> coverage;
	supervisor -.-> decide;
	supervisor -.-> estimate;
	supervisor -.-> fraud;
	finalize --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc

```
