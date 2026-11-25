"""D1 schedule previews are pure calculations and cannot create goals or tasks."""
from __future__ import annotations

import unittest
from datetime import date, timedelta

from app.services.study_plan_builder import (
    PlanBuildError, PlanParams, build_schedule, default_options, summarize_schedule,
)


class StudyPlanBuilderTests(unittest.TestCase):
    def setUp(self):
        self.monday = date(2026, 10, 12)
        self.chapters = [
            {"id": i, "title": f"Chapter {i}", "source_start": (i-1)*3500,
             "source_end": i*3500}
            for i in range(1, 31)
        ]

    def test_30_chapters_steady_no_weekend_and_one_task_per_chapter(self):
        params = PlanParams([0,1,2,3,4], 1, self.monday, [c["id"] for c in self.chapters])
        tasks = build_schedule(self.chapters, params)
        self.assertEqual(len(tasks),30)
        self.assertEqual([task.chapter_id for task in tasks],list(range(1,31)))
        self.assertEqual(len(set(task.planned_date for task in tasks)),30)
        self.assertTrue(all(task.planned_date.weekday()<5 for task in tasks))
        self.assertTrue(all(task.task_type=="learn" for task in tasks))
        self.assertTrue(all(task.minutes==17 for task in tasks))
        self.assertEqual(tasks[-1].planned_date,date(2026,11,20))

    def test_tuesday_and_thursday_adjustment_preview_dates(self):
        params=PlanParams([1,3],2,self.monday,[1,3,4,6,8])
        tasks=build_schedule(self.chapters,params)
        self.assertEqual([t.chapter_id for t in tasks],[1,3,4,6,8])
        self.assertTrue(all(t.planned_date.weekday() in (1,3) for t in tasks))
        self.assertEqual([t.planned_date for t in tasks[:2]],[self.monday+timedelta(days=1)]*2)
        self.assertEqual(len(set(t.planned_date for t in tasks)),3)
        self.assertEqual(summarize_schedule(tasks)["sessions"],3)

    def test_default_options_and_recommendation(self):
        options=default_options(self.chapters,self.monday)
        self.assertEqual({o.key for o in options},{"steady","relaxed","intensive"})
        self.assertEqual([o.key for o in options if o.recommended],["steady"])
        self.assertTrue(all(len(o.tasks)==30 for o in options))
        self.assertTrue(all(o.to_dict()["preview"]["tasks"] for o in options))

    def test_deadline_impossible_is_explicit_and_never_silent(self):
        deadline=self.monday+timedelta(days=1)
        options=default_options(self.chapters,self.monday,deadline)
        urgent=next(o for o in options if o.key=="deadline")
        self.assertTrue(urgent.deadline_warning)
        self.assertLessEqual(urgent.params.per_session,3)
        self.assertTrue(all(0<=w<=6 for w in urgent.params.weekdays))
        result=urgent.to_dict()["preview"]
        self.assertFalse(result["deadline"]["on_time"])
        self.assertGreater(result["deadline"]["late_days"],0)
        self.assertGreater(len(result["warnings"]),0)

    def test_relaxed_recommended_when_it_meets_deadline(self):
        deadline=self.monday+timedelta(days=21)
        five=self.chapters[:5]
        options=default_options(five,self.monday,deadline)
        feasible=[o for o in options if not o.deadline_warning]
        self.assertTrue(feasible)
        self.assertEqual(len([o for o in options if o.recommended]),1)
        self.assertIn([o.key for o in options if o.recommended][0],[o.key for o in feasible])

    def test_duplicate_schedules_filtered_for_tiny_books(self):
        two=self.chapters[:2]
        options=default_options(two,self.monday)
        signatures=[tuple(task.planned_date for task in o.tasks) for o in options]
        self.assertEqual(len(signatures),len(set(signatures)))

    def test_english_titles_and_unknown_minutes(self):
        chapter=[{"id":7,"title":"Background"}]
        tasks=build_schedule(chapter,PlanParams([0],1,self.monday,[7]),locale="en-US")
        self.assertEqual(tasks[0].title,"Study: Background")
        self.assertIsNone(tasks[0].minutes)
        self.assertIsNone(summarize_schedule(tasks)["minutes_per_session"])

    def test_rejects_unbounded_or_forged_inputs(self):
        samples=[
            PlanParams([],1,self.monday,[1]),
            PlanParams([0,0],1,self.monday,[1]),
            PlanParams([7],1,self.monday,[1]),
            PlanParams([0],4,self.monday,[1]),
            PlanParams([0],0,self.monday,[1]),
            PlanParams([0],1,self.monday,[]),
            PlanParams([0],1,self.monday,[1,1]),
            PlanParams([0],1,self.monday,[9999]),
        ]
        for params in samples:
            with self.subTest(params=params):
                with self.assertRaises(PlanBuildError):
                    build_schedule(self.chapters,params)

    def test_slow_once_a_week_cannot_plan_more_than_one_year(self):
        sixty = [{"id":i,"title":str(i)} for i in range(1,61)]
        with self.assertRaisesRegex(PlanBuildError,"一年内"):
            build_schedule(sixty,PlanParams([0],1,self.monday,
                                            [c["id"] for c in sixty]))

    def test_deadline_before_start_is_rejected(self):
        with self.assertRaisesRegex(PlanBuildError,"deadline"):
            default_options(self.chapters,self.monday,self.monday-timedelta(days=1))

    def test_duration_cap_for_large_chapter_and_inconsistent_offset(self):
        sample=[{"id":1,"title":"A","source_start":0,"source_end":1_000_000}]
        self.assertEqual(build_schedule(sample,PlanParams([0],1,self.monday,[1]))[0].minutes,90)
        broken=[{"id":1,"title":"A","source_start":10,"source_end":5}]
        with self.assertRaisesRegex(PlanBuildError,"inconsistent"):
            build_schedule(broken,PlanParams([0],1,self.monday,[1]))


if __name__=="__main__":
    unittest.main()
