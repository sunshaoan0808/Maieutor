"""Synthetic curriculum shape; never read a developer's private learning files."""

DATA = {
    "stages": [
        {
            "title": f"S{stage} · Synthetic curriculum stage",
            "objective": "Validate a versioned curriculum without real learner data.",
            "exit_criteria": "Require independent practice evidence before mastery.",
            "nodes": [
                {
                    "title": f"{code}{number:02d} · Synthetic curriculum node",
                    "why": "目标等级：L2。Synthetic, deterministic CI input.",
                    "assessment_criteria": "Explain, implement, test and later retest.",
                    "required": stage != 5,
                }
                for number in range(1, count + 1)
            ],
        }
        for stage, (code, count) in enumerate(
            (("A", 6), ("R", 6), ("G", 6), ("D", 4), ("E", 5), ("I", 3)),
            start=1,
        )
    ],
}
