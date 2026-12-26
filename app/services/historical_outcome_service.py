from __future__ import annotations

from datetime import datetime, timezone
import statistics
from typing import Sequence

from app.domain.historical_intelligence import (
    DimensionPerformance,
    HistoricalIntelligenceReport,
    HistoricalOutcomeMetrics,
    HistoricalSignal,
    ReliabilityLevel,
    ScoreBandPerformance,
)
from app.domain.opportunity_outcome import OpportunityOutcome, OutcomeLifecycleStatus


class HistoricalOutcomeService:
    """
    Deterministic calculation engine for historical opportunity performance and outcomes.
    Operates strictly on empirical outcome records without using an LLM.
    """

    MIN_SAMPLE_THRESHOLD: int = 5
    MEDIUM_SAMPLE_THRESHOLD: int = 10
    HIGH_SAMPLE_THRESHOLD: int = 20

    SCORE_BANDS: tuple[tuple[str, float, float], ...] = (
        ("90-100", 90.0, 100.0),
        ("80-89", 80.0, 89.99),
        ("70-79", 70.0, 79.99),
        ("60-69", 60.0, 69.99),
        ("below-60", 0.0, 59.99),
    )

    def calculate_metrics(
        self,
        outcomes: Sequence[OpportunityOutcome],
    ) -> HistoricalOutcomeMetrics:
        """
        Calculate deterministic aggregated metrics across a sequence of OpportunityOutcome records.
        """
        total_opportunities = len(outcomes)
        if total_opportunities == 0:
            return HistoricalOutcomeMetrics(
                total_opportunities=0,
                opportunities_selected=0,
                applications_made=0,
                responses_received=0,
                interviews_held=0,
                offers_received=0,
                wins_secured=0,
                rejections_received=0,
                no_responses_recorded=0,
                overall_response_rate=None,
                overall_interview_rate=None,
                overall_offer_rate=None,
                overall_win_rate=None,
                overall_rejection_rate=None,
                overall_no_response_rate=None,
                avg_response_time_hours=None,
                median_response_time_hours=None,
                total_earned_compensation=None,
            )

        selected_count = 0
        applications_count = 0
        responses_count = 0
        interviews_count = 0
        offers_count = 0
        wins_count = 0
        rejections_count = 0
        no_responses_count = 0
        response_times: list[float] = []
        earned_comp_total = 0.0
        has_earned_comp = False

        # Lifecycle status tracking
        applied_statuses = {
            OutcomeLifecycleStatus.APPLIED,
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
            OutcomeLifecycleStatus.REJECTED,
            OutcomeLifecycleStatus.NO_RESPONSE,
            OutcomeLifecycleStatus.WITHDRAWN,
        }

        response_statuses = {
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
        }

        interview_statuses = {
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
        }

        offer_statuses = {
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
        }

        for outcome in outcomes:
            selected_count += 1
            status = outcome.current_status

            # Count applications: explicitly applied or progressed past application
            is_applied = (
                outcome.applied_at is not None
                or status in applied_statuses
            )

            if is_applied:
                applications_count += 1

            if status in response_statuses or outcome.first_response_at is not None:
                responses_count += 1

            if status in interview_statuses:
                interviews_count += 1

            if status in offer_statuses:
                offers_count += 1

            if status == OutcomeLifecycleStatus.WON:
                wins_count += 1

            if status == OutcomeLifecycleStatus.REJECTED:
                rejections_count += 1

            if status == OutcomeLifecycleStatus.NO_RESPONSE:
                no_responses_count += 1

            if outcome.response_time_hours is not None:
                response_times.append(outcome.response_time_hours)

            if outcome.earned_compensation is not None:
                earned_comp_total += outcome.earned_compensation
                has_earned_comp = True

        # Calculate rates with zero-denominator safety (return None when 0 applications)
        def calc_rate(count: int, denom: int) -> float | None:
            if denom <= 0:
                return None
            return round(count / denom, 4)

        overall_response_rate = calc_rate(responses_count, applications_count)
        overall_interview_rate = calc_rate(interviews_count, applications_count)
        overall_offer_rate = calc_rate(offers_count, applications_count)
        overall_win_rate = calc_rate(wins_count, applications_count)
        overall_rejection_rate = calc_rate(rejections_count, applications_count)
        overall_no_response_rate = calc_rate(no_responses_count, applications_count)

        avg_resp_time = (
            round(statistics.mean(response_times), 2)
            if response_times
            else None
        )
        median_resp_time = (
            round(statistics.median(response_times), 2)
            if response_times
            else None
        )

        arrangements = self._calculate_dimension_performance(
            outcomes,
            dimension_name="work_arrangement",
            key_extractor=lambda o: (
                o.decision_snapshot.work_arrangement.value
                if o.decision_snapshot.work_arrangement is not None
                else "unknown"
            ),
        )

        sources = self._calculate_dimension_performance(
            outcomes,
            dimension_name="source",
            key_extractor=lambda o: (
                o.decision_snapshot.source.value
                if hasattr(o.decision_snapshot.source, "value")
                else str(o.decision_snapshot.source or "unknown")
            ),
        )

        priority_tiers = self._calculate_dimension_performance(
            outcomes,
            dimension_name="priority_tier",
            key_extractor=lambda o: o.decision_snapshot.priority.value,
        )

        recommendations = self._calculate_dimension_performance(
            outcomes,
            dimension_name="recommendation",
            key_extractor=lambda o: o.decision_snapshot.recommendation.value,
        )

        skills = self._calculate_skill_performance(outcomes)
        score_bands = self._calculate_score_band_performance(outcomes)

        return HistoricalOutcomeMetrics(
            total_opportunities=total_opportunities,
            opportunities_selected=selected_count,
            applications_made=applications_count,
            responses_received=responses_count,
            interviews_held=interviews_count,
            offers_received=offers_count,
            wins_secured=wins_count,
            rejections_received=rejections_count,
            no_responses_recorded=no_responses_count,
            overall_response_rate=overall_response_rate,
            overall_interview_rate=overall_interview_rate,
            overall_offer_rate=overall_offer_rate,
            overall_win_rate=overall_win_rate,
            overall_rejection_rate=overall_rejection_rate,
            overall_no_response_rate=overall_no_response_rate,
            avg_response_time_hours=avg_resp_time,
            median_response_time_hours=median_resp_time,
            total_earned_compensation=earned_comp_total if has_earned_comp else None,
            arrangements=tuple(arrangements),
            sources=tuple(sources),
            priority_tiers=tuple(priority_tiers),
            score_bands=tuple(score_bands),
            recommendations=tuple(recommendations),
            skills=tuple(skills),
        )

    def generate_intelligence_report(
        self,
        outcomes: Sequence[OpportunityOutcome],
    ) -> HistoricalIntelligenceReport:
        """
        Generate a structured HistoricalIntelligenceReport with deterministic signals and reliability indicators.
        """
        metrics = self.calculate_metrics(outcomes)
        reliability = self._assess_reliability(metrics.applications_made)
        signals = self._extract_signals(metrics, reliability)

        return HistoricalIntelligenceReport(
            metrics=metrics,
            reliability=reliability,
            signals=tuple(signals),
            minimum_sample_threshold=self.MIN_SAMPLE_THRESHOLD,
        )

    def _assess_reliability(self, sample_size: int) -> ReliabilityLevel:
        if sample_size >= self.HIGH_SAMPLE_THRESHOLD:
            return ReliabilityLevel.HIGH
        if sample_size >= self.MEDIUM_SAMPLE_THRESHOLD:
            return ReliabilityLevel.MEDIUM
        if sample_size >= self.MIN_SAMPLE_THRESHOLD:
            return ReliabilityLevel.LOW
        return ReliabilityLevel.INSUFFICIENT_DATA

    def _calculate_dimension_performance(
        self,
        outcomes: Sequence[OpportunityOutcome],
        dimension_name: str,
        key_extractor: callable,
    ) -> list[DimensionPerformance]:
        groups: dict[str, list[OpportunityOutcome]] = {}
        for o in outcomes:
            key = key_extractor(o)
            groups.setdefault(key, []).append(o)

        results: list[DimensionPerformance] = []
        for key, items in sorted(groups.items()):
            tot = len(items)
            apps = 0
            resps = 0
            ints = 0
            offs = 0
            wins = 0
            rejs = 0
            no_resps = 0
            resp_times: list[float] = []

            for it in items:
                st = it.current_status
                is_app = it.applied_at is not None or st in {
                    OutcomeLifecycleStatus.APPLIED,
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                    OutcomeLifecycleStatus.REJECTED,
                    OutcomeLifecycleStatus.NO_RESPONSE,
                    OutcomeLifecycleStatus.WITHDRAWN,
                }
                if is_app:
                    apps += 1
                if st in {
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                } or it.first_response_at is not None:
                    resps += 1
                if st in {
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }:
                    ints += 1
                if st in {
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }:
                    offs += 1
                if st == OutcomeLifecycleStatus.WON:
                    wins += 1
                if st == OutcomeLifecycleStatus.REJECTED:
                    rejs += 1
                if st == OutcomeLifecycleStatus.NO_RESPONSE:
                    no_resps += 1
                if it.response_time_hours is not None:
                    resp_times.append(it.response_time_hours)

            resp_rate = round(resps / apps, 4) if apps > 0 else None
            int_rate = round(ints / apps, 4) if apps > 0 else None
            off_rate = round(offs / apps, 4) if apps > 0 else None
            win_rate = round(wins / apps, 4) if apps > 0 else None
            rej_rate = round(rejs / apps, 4) if apps > 0 else None
            no_resp_rate = round(no_resps / apps, 4) if apps > 0 else None
            avg_resp_time = round(statistics.mean(resp_times), 2) if resp_times else None

            results.append(
                DimensionPerformance(
                    dimension_name=dimension_name,
                    dimension_value=key,
                    total_opportunities=tot,
                    applications=apps,
                    responses=resps,
                    interviews=ints,
                    offers=offs,
                    wins=wins,
                    rejections=rejs,
                    no_responses=no_resps,
                    response_rate=resp_rate,
                    interview_rate=int_rate,
                    offer_rate=off_rate,
                    win_rate=win_rate,
                    rejection_rate=rej_rate,
                    no_response_rate=no_resp_rate,
                    avg_response_time_hours=avg_resp_time,
                )
            )
        return results

    def _calculate_skill_performance(
        self,
        outcomes: Sequence[OpportunityOutcome],
    ) -> list[DimensionPerformance]:
        skill_groups: dict[str, list[OpportunityOutcome]] = {}
        for o in outcomes:
            for skill in o.decision_snapshot.skill_matches:
                norm = skill.strip().lower()
                if norm:
                    skill_groups.setdefault(norm, []).append(o)

        results: list[DimensionPerformance] = []
        for skill_name, items in sorted(skill_groups.items()):
            tot = len(items)
            apps = sum(
                1
                for it in items
                if it.applied_at is not None
                or it.current_status
                in {
                    OutcomeLifecycleStatus.APPLIED,
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                    OutcomeLifecycleStatus.REJECTED,
                    OutcomeLifecycleStatus.NO_RESPONSE,
                    OutcomeLifecycleStatus.WITHDRAWN,
                }
            )
            resps = sum(
                1
                for it in items
                if it.first_response_at is not None
                or it.current_status
                in {
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            ints = sum(
                1
                for it in items
                if it.current_status
                in {
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            offs = sum(
                1
                for it in items
                if it.current_status
                in {
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            wins = sum(1 for it in items if it.current_status == OutcomeLifecycleStatus.WON)
            rejs = sum(1 for it in items if it.current_status == OutcomeLifecycleStatus.REJECTED)
            no_resps = sum(1 for it in items if it.current_status == OutcomeLifecycleStatus.NO_RESPONSE)

            resp_rate = round(resps / apps, 4) if apps > 0 else None
            int_rate = round(ints / apps, 4) if apps > 0 else None
            win_rate = round(wins / apps, 4) if apps > 0 else None

            results.append(
                DimensionPerformance(
                    dimension_name="skill",
                    dimension_value=skill_name,
                    total_opportunities=tot,
                    applications=apps,
                    responses=resps,
                    interviews=ints,
                    offers=offs,
                    wins=wins,
                    rejections=rejs,
                    no_responses=no_resps,
                    response_rate=resp_rate,
                    interview_rate=int_rate,
                    win_rate=win_rate,
                )
            )
        return results

    def _calculate_score_band_performance(
        self,
        outcomes: Sequence[OpportunityOutcome],
    ) -> list[ScoreBandPerformance]:
        results: list[ScoreBandPerformance] = []
        for band_name, min_score, max_score in self.SCORE_BANDS:
            band_items = [
                o
                for o in outcomes
                if min_score <= o.decision_snapshot.opportunity_score <= max_score
            ]
            tot = len(band_items)
            apps = sum(
                1
                for it in band_items
                if it.applied_at is not None
                or it.current_status
                in {
                    OutcomeLifecycleStatus.APPLIED,
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                    OutcomeLifecycleStatus.REJECTED,
                    OutcomeLifecycleStatus.NO_RESPONSE,
                    OutcomeLifecycleStatus.WITHDRAWN,
                }
            )
            resps = sum(
                1
                for it in band_items
                if it.first_response_at is not None
                or it.current_status
                in {
                    OutcomeLifecycleStatus.RESPONSE_RECEIVED,
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            ints = sum(
                1
                for it in band_items
                if it.current_status
                in {
                    OutcomeLifecycleStatus.INTERVIEW,
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            offs = sum(
                1
                for it in band_items
                if it.current_status
                in {
                    OutcomeLifecycleStatus.OFFER,
                    OutcomeLifecycleStatus.WON,
                }
            )
            wins = sum(1 for it in band_items if it.current_status == OutcomeLifecycleStatus.WON)

            resp_rate = round(resps / apps, 4) if apps > 0 else None
            int_rate = round(ints / apps, 4) if apps > 0 else None
            win_rate = round(wins / apps, 4) if apps > 0 else None

            results.append(
                ScoreBandPerformance(
                    band_name=band_name,
                    min_score=min_score,
                    max_score=max_score,
                    total_opportunities=tot,
                    applications=apps,
                    responses=resps,
                    interviews=ints,
                    offers=offs,
                    wins=wins,
                    response_rate=resp_rate,
                    interview_rate=int_rate,
                    win_rate=win_rate,
                )
            )
        return results

    def _extract_signals(
        self,
        metrics: HistoricalOutcomeMetrics,
        overall_reliability: ReliabilityLevel,
    ) -> list[HistoricalSignal]:
        signals: list[HistoricalSignal] = []

        if overall_reliability == ReliabilityLevel.INSUFFICIENT_DATA:
            signals.append(
                HistoricalSignal(
                    signal_type="sample_size_insufficient",
                    dimension="system",
                    key="global",
                    description=(
                        f"Insufficient historical data ({metrics.applications_made} applications). "
                        f"At least {self.MIN_SAMPLE_THRESHOLD} applications required for empirical signals."
                    ),
                    sample_size=metrics.applications_made,
                    reliability=ReliabilityLevel.INSUFFICIENT_DATA,
                )
            )
            return signals

        overall_resp_rate = metrics.overall_response_rate or 0.0

        # Dimension signals: Arrangements
        for perf in metrics.arrangements:
            if perf.applications >= self.MIN_SAMPLE_THRESHOLD and perf.response_rate is not None:
                rel = self._assess_reliability(perf.applications)
                if perf.response_rate >= overall_resp_rate + 0.15:
                    signals.append(
                        HistoricalSignal(
                            signal_type="high_performing_arrangement",
                            dimension="work_arrangement",
                            key=perf.dimension_value,
                            description=(
                                f"Work arrangement '{perf.dimension_value}' exhibits higher response rate "
                                f"({perf.response_rate:.1%}) compared to average ({overall_resp_rate:.1%}) "
                                f"across {perf.applications} applications."
                            ),
                            sample_size=perf.applications,
                            reliability=rel,
                            metric_value=perf.response_rate,
                        )
                    )
                elif perf.response_rate <= max(0.0, overall_resp_rate - 0.15):
                    signals.append(
                        HistoricalSignal(
                            signal_type="underperforming_arrangement",
                            dimension="work_arrangement",
                            key=perf.dimension_value,
                            description=(
                                f"Work arrangement '{perf.dimension_value}' exhibits lower response rate "
                                f"({perf.response_rate:.1%}) compared to average ({overall_resp_rate:.1%}) "
                                f"across {perf.applications} applications."
                            ),
                            sample_size=perf.applications,
                            reliability=rel,
                            metric_value=perf.response_rate,
                        )
                    )

        # Dimension signals: Sources
        for perf in metrics.sources:
            if perf.applications >= self.MIN_SAMPLE_THRESHOLD and perf.response_rate is not None:
                rel = self._assess_reliability(perf.applications)
                if perf.response_rate >= overall_resp_rate + 0.15:
                    signals.append(
                        HistoricalSignal(
                            signal_type="high_performing_source",
                            dimension="source",
                            key=perf.dimension_value,
                            description=(
                                f"Source '{perf.dimension_value}' produces strong response rate "
                                f"({perf.response_rate:.1%}) across {perf.applications} applications."
                            ),
                            sample_size=perf.applications,
                            reliability=rel,
                            metric_value=perf.response_rate,
                        )
                    )

        # Score band signals
        for band in metrics.score_bands:
            if band.applications >= self.MIN_SAMPLE_THRESHOLD and band.response_rate is not None:
                rel = self._assess_reliability(band.applications)
                if band.response_rate > overall_resp_rate:
                    signals.append(
                        HistoricalSignal(
                            signal_type="effective_score_band",
                            dimension="score_band",
                            key=band.band_name,
                            description=(
                                f"Score band '{band.band_name}' correlates with above-average response rate "
                                f"({band.response_rate:.1%}) across {band.applications} applications."
                            ),
                            sample_size=band.applications,
                            reliability=rel,
                            metric_value=band.response_rate,
                        )
                    )

        return signals
