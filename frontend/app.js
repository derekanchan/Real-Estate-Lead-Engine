/**
 * Real Estate Lead Engine — Operator Review Dashboard SPA
 * Clean, modern client communicating exclusively with backend REST API contracts.
 */

(() => {
  'use strict';

  // --- State Management ---
  const state = {
    opportunities: [],
    filteredOpportunities: [],
    selectedOpportunity: null,
    selectedDoc: null,
    selectedAdaptive: null,
    selectedHistory: null,
    selectedHumanReview: null,
    currentTab: 'review',
    selectedDecision: 'yes',
    isSubmittingDecision: false,
    pendingAction: null,
    pendingPostApp: null,
    filters: {
      search: '',
      state: 'all',
      priority: 'all',
      recommendation: 'all'
    },
    // All Jobs Search, Browse & Pagination State (Phase 6B)
    viewMode: 'queue',
    allJobs: [],
    allJobsPage: 1,
    allJobsPageSize: 25,
    allJobsTotal: 0,
    allJobsTotalPages: 1,
    allJobsFilters: {
      q: '',
      stage_a: 'all',
      stage_b: 'all',
      human_review: 'all',
      sort: 'priority'
    },
    searchDebounceTimer: null
  };

  // --- Decision Sub-Status Taxonomy ---
  const SUB_STATUS_OPTIONS = {
    yes: [
      { value: 'ready_for_tailoring', label: 'ready_for_tailoring — Ready for tailoring preparation' }
    ],
    maybe: [
      { value: 'needs_info', label: 'needs_info — Requires additional facts / clarification' },
      { value: 'deferred', label: 'deferred — Postponed to subsequent review cycle' }
    ],
    no: [
      { value: 'rejected_deal_breaker', label: 'rejected_deal_breaker — Conflicts with core profile boundaries' },
      { value: 'rejected_credential', label: 'rejected_credential — Strict degree or credential requirement' },
      { value: 'rejected_compensation', label: 'rejected_compensation — Compensation out of alignment' },
      { value: 'rejected_other', label: 'rejected_other — Other operator rejection rationale' }
    ]
  };

  // --- DOM Element References ---
  const el = {
    healthIndicator: document.getElementById('healthIndicator'),
    healthStatusText: document.getElementById('healthStatusText'),
    btnRefreshQueue: document.getElementById('btnRefreshQueue'),
    summaryQueueCount: document.getElementById('summaryQueueCount'),
    summaryStatusLabel: document.getElementById('summaryStatusLabel'),

    // View Switcher (Phase 6B)
    tabModeQueue: document.getElementById('tabModeQueue'),
    tabModeAll: document.getElementById('tabModeAll'),
    queueControls: document.getElementById('queueControls'),
    allJobsControls: document.getElementById('allJobsControls'),
    allJobsUniverseCount: document.getElementById('allJobsUniverseCount'),

    // Top-25 Queue Search & Filters
    searchInput: document.getElementById('searchInput'),
    btnClearSearch: document.getElementById('btnClearSearch'),
    filterState: document.getElementById('filterState'),
    filterPriority: document.getElementById('filterPriority'),
    filterRecommendation: document.getElementById('filterRecommendation'),

    // All Jobs Search, Filters & Pagination (Phase 6B)
    allJobsSearchInput: document.getElementById('allJobsSearchInput'),
    btnAllJobsClearSearch: document.getElementById('btnAllJobsClearSearch'),
    allJobsFilterStageA: document.getElementById('allJobsFilterStageA'),
    allJobsFilterStageB: document.getElementById('allJobsFilterStageB'),
    allJobsFilterHumanReview: document.getElementById('allJobsFilterHumanReview'),
    allJobsSort: document.getElementById('allJobsSort'),
    allJobsPagination: document.getElementById('allJobsPagination'),
    btnAllJobsPrev: document.getElementById('btnAllJobsPrev'),
    btnAllJobsNext: document.getElementById('btnAllJobsNext'),
    allJobsPaginationInfo: document.getElementById('allJobsPaginationInfo'),
    allJobsPageSize: document.getElementById('allJobsPageSize'),

    // Queue List
    queueCards: document.getElementById('queueCards'),
    queueLoadingState: document.getElementById('queueLoadingState'),
    queueEmptyState: document.getElementById('queueEmptyState'),

    // All Jobs List (Phase 6B)
    allJobsCards: document.getElementById('allJobsCards'),
    allJobsLoadingState: document.getElementById('allJobsLoadingState'),
    allJobsEmptyState: document.getElementById('allJobsEmptyState'),

    // Detail Panel
    detailPanel: document.getElementById('detailPanel'),
    detailEmptyState: document.getElementById('detailEmptyState'),
    detailLoadingState: document.getElementById('detailLoadingState'),
    detailContent: document.getElementById('detailContent'),

    // Detail Header
    detailQueueRankBadge: document.getElementById('detailQueueRankBadge'),
    detailPriorityRankBadge: document.getElementById('detailPriorityRankBadge'),
    detailSourceBadge: document.getElementById('detailSourceBadge'),
    detailStatusBadge: document.getElementById('detailStatusBadge'),
    detailEvaluatedDate: document.getElementById('detailEvaluatedDate'),
    detailTitle: document.getElementById('detailTitle'),
    detailCompany: document.getElementById('detailCompany'),
    detailIdTag: document.getElementById('detailIdTag'),
    btnOpenSourceUrl: document.getElementById('btnOpenSourceUrl'),

    // Stage A KPI
    detailScoreValue: document.getElementById('detailScoreValue'),
    detailPriorityBadge: document.getElementById('detailPriorityBadge'),
    detailRecommendationBadge: document.getElementById('detailRecommendationBadge'),
    detailConfidenceValue: document.getElementById('detailConfidenceValue'),
    detailStageASubtext: document.getElementById('detailStageASubtext'),

    // Stage B KPI
    detailSuitabilityScoreValue: document.getElementById('detailSuitabilityScoreValue'),
    detailSuitabilityRecommendationBadge: document.getElementById('detailSuitabilityRecommendationBadge'),
    detailSuitabilityConfidenceValue: document.getElementById('detailSuitabilityConfidenceValue'),
    detailSuitabilityStaleBadge: document.getElementById('detailSuitabilityStaleBadge'),
    detailStageBSubtext: document.getElementById('detailStageBSubtext'),

    // Human Review KPI
    detailHumanDecisionBadge: document.getElementById('detailHumanDecisionBadge'),
    detailHumanSubStatusBadge: document.getElementById('detailHumanSubStatusBadge'),
    detailHumanDecidedAt: document.getElementById('detailHumanDecidedAt'),

    // Legacy Action Buttons (Quarantined)
    btnActionApprove: document.getElementById('btnActionApprove'),
    btnActionReject: document.getElementById('btnActionReject'),
    btnActionHold: document.getElementById('btnActionHold'),
    btnActionDraftSubmit: document.getElementById('btnActionDraftSubmit'),

    // Post-Application Action Buttons (Phase 3D - Quarantined)
    btnActionResponse: document.getElementById('btnActionResponse'),
    btnActionInterview: document.getElementById('btnActionInterview'),
    btnActionOffer: document.getElementById('btnActionOffer'),
    btnActionWon: document.getElementById('btnActionWon'),
    btnActionPostReject: document.getElementById('btnActionPostReject'),
    btnActionWithdraw: document.getElementById('btnActionWithdraw'),

    // Tabs
    tabBtns: document.querySelectorAll('.tab-btn'),
    tabPanes: document.querySelectorAll('.tab-pane'),

    // Operator Review Tab & Cockpit
    paneReview: document.getElementById('paneReview'),
    staleStageBAlert: document.getElementById('staleStageBAlert'),
    staleStageBMessage: document.getElementById('staleStageBMessage'),
    dealBreakerAlert: document.getElementById('dealBreakerAlert'),
    dealBreakerMessage: document.getElementById('dealBreakerMessage'),
    cockpitDecisionBadge: document.getElementById('cockpitDecisionBadge'),
    btnSelectYes: document.getElementById('btnSelectYes'),
    btnSelectMaybe: document.getElementById('btnSelectMaybe'),
    btnSelectNo: document.getElementById('btnSelectNo'),
    selectSubStatus: document.getElementById('selectSubStatus'),
    inputReviewerIdentity: document.getElementById('inputReviewerIdentity'),
    inputDecisionReason: document.getElementById('inputDecisionReason'),
    inputDecisionNotes: document.getElementById('inputDecisionNotes'),
    btnSubmitDecision: document.getElementById('btnSubmitDecision'),
    decisionSubmitSpinner: document.getElementById('decisionSubmitSpinner'),
    decisionSubmitText: document.getElementById('decisionSubmitText'),
    reviewSuitabilitySummary: document.getElementById('reviewSuitabilitySummary'),
    reviewPositiveBadges: document.getElementById('reviewPositiveBadges'),
    reviewTopReasons: document.getElementById('reviewTopReasons'),

    // Stage B Suitability Tab
    paneSuitability: document.getElementById('paneSuitability'),
    suitProfileVersionBadge: document.getElementById('suitProfileVersionBadge'),
    suitEvaluatorVersionBadge: document.getElementById('suitEvaluatorVersionBadge'),
    suitabilityDimensionsGrid: document.getElementById('suitabilityDimensionsGrid'),
    suitabilityBadgesFull: document.getElementById('suitabilityBadgesFull'),
    suitabilityReviewReasonsList: document.getElementById('suitabilityReviewReasonsList'),

    // Blockers & Gaps Tab
    paneBlockers: document.getElementById('paneBlockers'),
    blockersHardList: document.getElementById('blockersHardList'),
    blockersToolGapsList: document.getElementById('blockersToolGapsList'),

    // Decision History Tab
    paneReviewHistory: document.getElementById('paneReviewHistory'),
    historyCurrentDecisionBadge: document.getElementById('historyCurrentDecisionBadge'),
    humanReviewTimeline: document.getElementById('humanReviewTimeline'),

    // Tailoring Preparation Tab (Phase 4D)
    paneTailoring: document.getElementById('paneTailoring'),
    tailoringLockoutBanner: document.getElementById('tailoringLockoutBanner'),
    tailoringLockoutTitle: document.getElementById('tailoringLockoutTitle'),
    tailoringLockoutMessage: document.getElementById('tailoringLockoutMessage'),
    tailoringContentContainer: document.getElementById('tailoringContentContainer'),
    tailoringRoleArchetype: document.getElementById('tailoringRoleArchetype'),
    tailoringProfileVer: document.getElementById('tailoringProfileVer'),
    tailoringSynthVer: document.getElementById('tailoringSynthVer'),
    tailoringConfidence: document.getElementById('tailoringConfidence'),
    tailoringHeadline: document.getElementById('tailoringHeadline'),
    tailoringPitch: document.getElementById('tailoringPitch'),
    tailoringSummary: document.getElementById('tailoringSummary'),
    tailoringBulletsList: document.getElementById('tailoringBulletsList'),
    tailoringDemonstratedSkills: document.getElementById('tailoringDemonstratedSkills'),
    tailoringLearnableGaps: document.getElementById('tailoringLearnableGaps'),
    tailoringProhibitedClaims: document.getElementById('tailoringProhibitedClaims'),
    tailoringCredentialNote: document.getElementById('tailoringCredentialNote'),
    tailoringUnknownsNote: document.getElementById('tailoringUnknownsNote'),
    tailoringTalkingPoints: document.getElementById('tailoringTalkingPoints'),
    tailoringCandidateQuestions: document.getElementById('tailoringCandidateQuestions'),
    tailoringEmployerQuestions: document.getElementById('tailoringEmployerQuestions'),
    tailoringClSalutation: document.getElementById('tailoringClSalutation'),
    tailoringClOpening: document.getElementById('tailoringClOpening'),
    tailoringClThemes: document.getElementById('tailoringClThemes'),
    tailoringClClosing: document.getElementById('tailoringClClosing'),
    tailoringTraceabilityBody: document.getElementById('tailoringTraceabilityBody'),

    // Tab Contents (Overview & Evidence)
    docIdDisplay: document.getElementById('docIdDisplay'),
    docCollectedDate: document.getElementById('docCollectedDate'),
    docRawContent: document.getElementById('docRawContent'),
    evidenceList: document.getElementById('evidenceList'),
    adaptiveBaseScore: document.getElementById('adaptiveBaseScore'),
    adaptiveAdjScore: document.getElementById('adaptiveAdjScore'),
    adaptiveFinalScore: document.getElementById('adaptiveFinalScore'),
    adaptiveReliabilityBadge: document.getElementById('adaptiveReliabilityBadge'),
    adaptiveExplanation: document.getElementById('adaptiveExplanation'),
    appliedSignalsList: document.getElementById('appliedSignalsList'),
    outcomeStatusBadge: document.getElementById('outcomeStatusBadge'),
    eventTimeline: document.getElementById('eventTimeline'),

    // Pipeline Analytics (Phase 5B)
    paneAnalytics: document.getElementById('paneAnalytics'),
    btnRefreshAnalytics: document.getElementById('btnRefreshAnalytics'),
    analyticsLoadingState: document.getElementById('analyticsLoadingState'),
    analyticsErrorState: document.getElementById('analyticsErrorState'),
    analyticsErrorTitle: document.getElementById('analyticsErrorTitle'),
    analyticsErrorMessage: document.getElementById('analyticsErrorMessage'),
    analyticsEmptyBanner: document.getElementById('analyticsEmptyBanner'),
    analyticsContent: document.getElementById('analyticsContent'),
    kpiTotalOpps: document.getElementById('kpiTotalOpps'),
    kpiReviewed: document.getElementById('kpiReviewed'),
    kpiReviewedRate: document.getElementById('kpiReviewedRate'),
    kpiApplications: document.getElementById('kpiApplications'),
    kpiAppRate: document.getElementById('kpiAppRate'),
    kpiResponses: document.getElementById('kpiResponses'),
    kpiResponseRate: document.getElementById('kpiResponseRate'),
    kpiInterviews: document.getElementById('kpiInterviews'),
    kpiInterviewRate: document.getElementById('kpiInterviewRate'),
    kpiOffers: document.getElementById('kpiOffers'),
    kpiOfferRate: document.getElementById('kpiOfferRate'),
    kpiWins: document.getElementById('kpiWins'),
    kpiWinRate: document.getElementById('kpiWinRate'),
    funnelBars: document.getElementById('funnelBars'),
    sourcesTableBody: document.getElementById('sourcesTableBody'),
    scoreBandsTableBody: document.getElementById('scoreBandsTableBody'),
    analyticsSignalsList: document.getElementById('analyticsSignalsList'),

    // Confirmation Modal Dialog (Legacy)
    decisionDialog: document.getElementById('decisionDialog'),
    dialogJobTitle: document.getElementById('dialogJobTitle'),
    dialogActionTag: document.getElementById('dialogActionTag'),
    dialogTargetState: document.getElementById('dialogTargetState'),
    dialogReason: document.getElementById('dialogReason'),
    dialogNotes: document.getElementById('dialogNotes'),
    dialogReviewer: document.getElementById('dialogReviewer'),
    btnDialogConfirm: document.getElementById('btnDialogConfirm'),
    btnDialogCancel: document.getElementById('btnDialogCancel'),
    btnDialogClose: document.getElementById('btnDialogClose'),

    // Application Submission Modal Dialog (Legacy)
    submissionDialog: document.getElementById('submissionDialog'),
    subDialogJobTitle: document.getElementById('subDialogJobTitle'),
    subChannelSelect: document.getElementById('subChannelSelect'),
    subConfirmationRef: document.getElementById('subConfirmationRef'),
    subCustomNotes: document.getElementById('subCustomNotes'),
    subApplicant: document.getElementById('subApplicant'),
    btnSubDialogConfirm: document.getElementById('btnSubDialogConfirm'),
    btnSubDialogCancel: document.getElementById('btnSubDialogCancel'),
    btnSubDialogClose: document.getElementById('btnSubDialogClose'),
    btnTailorAI: document.getElementById('btnTailorAI'),
    tailorLoading: document.getElementById('tailorLoading'),

    // Post-Application Modal Dialog (Phase 3D - Legacy)
    postAppDialog: document.getElementById('postAppDialog'),
    postAppJobTitle: document.getElementById('postAppJobTitle'),
    postAppActionTag: document.getElementById('postAppActionTag'),
    postAppTargetState: document.getElementById('postAppTargetState'),
    groupContactName: document.getElementById('groupContactName'),
    postAppContactName: document.getElementById('postAppContactName'),
    groupInterviewStage: document.getElementById('groupInterviewStage'),
    postAppInterviewStage: document.getElementById('postAppInterviewStage'),
    groupCompensation: document.getElementById('groupCompensation'),
    postAppCompensation: document.getElementById('postAppCompensation'),
    postAppReason: document.getElementById('postAppReason'),
    postAppNotes: document.getElementById('postAppNotes'),
    postAppReviewer: document.getElementById('postAppReviewer'),
    btnPostAppConfirm: document.getElementById('btnPostAppConfirm'),
    btnPostAppCancel: document.getElementById('btnPostAppCancel'),
    btnPostAppClose: document.getElementById('btnPostAppClose'),

    // Toast Container
    toastContainer: document.getElementById('toastContainer')
  };

  // --- API Client ---
  const API = {
    async checkHealth() {
      try {
        const res = await fetch('/health');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
      } catch (err) {
        return { status: 'error', message: err.message };
      }
    },

    async getLiveQueue() {
      const res = await fetch('/api/v1/queue');
      if (!res.ok) throw new Error(`Failed to load rolling top-25 queue (HTTP ${res.status})`);
      return await res.json();
    },

    async getAllOpportunities(params = {}) {
      const searchParams = new URLSearchParams();
      if (params.page !== undefined) searchParams.set('page', params.page);
      if (params.page_size !== undefined) searchParams.set('page_size', params.page_size);
      if (params.q) searchParams.set('q', params.q);
      if (params.stage_a && params.stage_a !== 'all') searchParams.set('stage_a', params.stage_a);
      if (params.stage_b && params.stage_b !== 'all') searchParams.set('stage_b', params.stage_b);
      if (params.human_review && params.human_review !== 'all') searchParams.set('human_review', params.human_review);
      if (params.sort) searchParams.set('sort', params.sort);
      const qs = searchParams.toString();
      const url = `/api/v1/opportunities${qs ? `?${qs}` : ''}`;
      const res = await fetch(url);
      if (!res.ok) throw new Error(`Failed to load opportunities (HTTP ${res.status})`);
      return await res.json();
    },

    async getOpportunityDossier(opportunityId) {
      const res = await fetch(`/api/v1/opportunities/${encodeURIComponent(opportunityId)}/dossier`);
      if (!res.ok) throw new Error(`Failed to load opportunity dossier (HTTP ${res.status})`);
      return await res.json();
    },

    async getHumanReview(opportunityId) {
      const res = await fetch(`/api/v1/opportunities/${encodeURIComponent(opportunityId)}/reviews`);
      if (!res.ok) {
        let errMsg = `Failed to load human review (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    },

    async recordHumanReview(opportunityId, payload) {
      const res = await fetch(`/api/v1/opportunities/${encodeURIComponent(opportunityId)}/reviews`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        let errMsg = `Failed to record review decision (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    },

    async getTodayOpportunities(stateFilter = null) {
      let url = '/opportunities/today';
      if (stateFilter && stateFilter !== 'all') {
        url += `?state=${encodeURIComponent(stateFilter)}`;
      }
      const res = await fetch(url);
      if (!res.ok) throw new Error(`Failed to load queue (HTTP ${res.status})`);
      return await res.json();
    },

    async getOpportunityById(id) {
      const res = await fetch(`/opportunities/${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error(`Failed to load opportunity (HTTP ${res.status})`);
      return await res.json();
    },

    async getJobDocument(documentId) {
      const res = await fetch(`/jobs/${encodeURIComponent(documentId)}`);
      if (!res.ok) throw new Error(`Failed to load job document (HTTP ${res.status})`);
      return await res.json();
    },

    async getAdaptiveIntelligence(opportunityId) {
      const res = await fetch(`/opportunities/${encodeURIComponent(opportunityId)}/adaptive-intelligence`);
      if (!res.ok) throw new Error(`Failed to load adaptive intelligence (HTTP ${res.status})`);
      return await res.json();
    },

    async getOpportunityHistory(opportunityId) {
      const res = await fetch(`/opportunities/${encodeURIComponent(opportunityId)}/history`);
      if (!res.ok) throw new Error(`Failed to load history (HTTP ${res.status})`);
      return await res.json();
    },

    async getAnalyticsOverview() {
      const res = await fetch('/api/v1/analytics/overview');
      if (!res.ok) throw new Error(`Failed to load analytics (HTTP ${res.status})`);
      return await res.json();
    },

    async getTailoringSynthesis(opportunityId) {
      const res = await fetch(`/api/v1/opportunities/${encodeURIComponent(opportunityId)}/tailoring-synthesis`);
      if (!res.ok) {
        let errMsg = `Tailoring synthesis unavailable (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    },

    async recordOutcomeEvent(opportunityId, payload) {
      const res = await fetch(`/opportunities/${encodeURIComponent(opportunityId)}/outcomes/events`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        let errMsg = `Failed to record decision (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    },

    async tailorOpportunity(opportunityId) {
      const res = await fetch(`/opportunities/${encodeURIComponent(opportunityId)}/tailor`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
      if (!res.ok) {
        let errMsg = `Tailoring failed (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    },

    async submitApplication(opportunityId, payload) {
      const res = await fetch(`/opportunities/${encodeURIComponent(opportunityId)}/submissions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        let errMsg = `Failed to submit application (HTTP ${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.detail) errMsg = errJson.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return await res.json();
    }
  };

  // --- UI Notification Helper ---
  function showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;

    const icon = document.createElement('span');
    icon.textContent = type === 'success' ? '✓' : (type === 'error' ? '✕' : 'ℹ');

    const text = document.createElement('span');
    text.textContent = message;

    toast.appendChild(icon);
    toast.appendChild(text);
    el.toastContainer.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(10px)';
      toast.style.transition = 'all 0.2s ease';
      setTimeout(() => toast.remove(), 200);
    }, 4000);
  }

  // --- Safe Text Node Escaping ---
  function safeText(str, fallback = '--') {
    return (str !== null && str !== undefined && String(str).trim() !== '') ? String(str) : fallback;
  }

  function formatRate(rate) {
    if (rate === null || rate === undefined || isNaN(rate)) return '--';
    return `${(Number(rate) * 100).toFixed(1)}%`;
  }

  // --- Health Check Execution ---
  async function updateHealthStatus() {
    const data = await API.checkHealth();
    if (data.status === 'ok') {
      el.healthIndicator.className = 'health-indicator healthy';
      el.healthStatusText.textContent = 'API Online';
    } else {
      el.healthIndicator.className = 'health-indicator unhealthy';
      el.healthStatusText.textContent = 'API Unavailable';
    }
  }

  // --- Queue Loading and Rendering ---
  async function loadQueue() {
    el.queueLoadingState.style.display = 'block';
    el.queueEmptyState.style.display = 'none';
    el.queueCards.innerHTML = '';
    el.summaryStatusLabel.textContent = 'Refreshing...';

    try {
      const data = await API.getLiveQueue();
      state.opportunities = data.queue || [];
      state.queueCapacity = data.capacity || 25;
      applyFilters();
      el.summaryStatusLabel.textContent = 'Active';
    } catch (err) {
      showToast(err.message, 'error');
      el.queueEmptyState.style.display = 'block';
      el.summaryStatusLabel.textContent = 'Error';
    } finally {
      el.queueLoadingState.style.display = 'none';
    }
  }

  function applyFilters() {
    const { search, priority, recommendation } = state.filters;
    const query = search.toLowerCase().trim();

    state.filteredOpportunities = state.opportunities.filter(opp => {
      // Search title / company
      const title = (opp.job_title || '').toLowerCase();
      const company = (opp.company || '').toLowerCase();
      if (query && !title.includes(query) && !company.includes(query)) {
        return false;
      }

      // Priority filter
      if (priority !== 'all') {
        if ((opp.priority || '').toLowerCase() !== priority.toLowerCase()) return false;
      }

      // Recommendation filter
      if (recommendation !== 'all') {
        if ((opp.recommendation || '').toLowerCase() !== recommendation.toLowerCase()) return false;
      }

      return true;
    });

    renderQueueCards();
    el.summaryQueueCount.textContent = `${state.filteredOpportunities.length} / ${state.queueCapacity || 25}`;
  }

  function renderQueueCards() {
    el.queueCards.innerHTML = '';

    if (state.filteredOpportunities.length === 0) {
      el.queueEmptyState.style.display = 'block';
      return;
    }
    el.queueEmptyState.style.display = 'none';

    state.filteredOpportunities.forEach(opp => {
      const card = document.createElement('div');
      const isSelected = state.selectedOpportunity && state.selectedOpportunity.id === opp.id;
      card.className = `queue-card ${isSelected ? 'active' : ''}`;
      card.setAttribute('role', 'listitem');
      card.setAttribute('tabindex', '0');

      // Top Row: Rank Badge, Title + Company, Stage A Score
      const cardTop = document.createElement('div');
      cardTop.className = 'card-top';

      if (opp.queue_position !== undefined && opp.queue_position !== null) {
        const rankBadge = document.createElement('div');
        rankBadge.className = 'card-rank-badge';
        rankBadge.textContent = `#${opp.queue_position}`;
        rankBadge.title = `Top-25 Queue Position: #${opp.queue_position}`;
        cardTop.appendChild(rankBadge);
      }

      const titleGroup = document.createElement('div');
      const titleEl = document.createElement('div');
      titleEl.className = 'card-title';
      titleEl.textContent = safeText(opp.job_title, 'Untitled Position');

      const companyEl = document.createElement('div');
      companyEl.className = 'card-company';
      companyEl.textContent = safeText(opp.company, 'Unknown Company');

      titleGroup.appendChild(titleEl);
      titleGroup.appendChild(companyEl);

      const scoreEl = document.createElement('div');
      scoreEl.className = 'card-score-badge';
      scoreEl.textContent = `${Number(opp.opportunity_score || opp.stage_a?.opportunity_score || 0).toFixed(1)}`;
      scoreEl.title = `Stage A Score: ${opp.opportunity_score} / 100`;

      cardTop.appendChild(titleGroup);
      cardTop.appendChild(scoreEl);

      // Badges Row 1: Stage A Recommendation, Priority, Pipeline Status
      const badgesRow1 = document.createElement('div');
      badgesRow1.className = 'card-badges';

      const stageARec = (opp.stage_a?.recommendation || opp.recommendation || 'SKIP').toUpperCase();
      const recBadge = document.createElement('span');
      recBadge.className = `badge badge-rec ${stageARec.toLowerCase()}`;
      recBadge.textContent = `Stage A: ${stageARec}`;

      const priorityBadge = document.createElement('span');
      const prio = (opp.stage_a?.priority || opp.priority || 'LOW').toUpperCase();
      priorityBadge.className = `badge badge-priority ${prio.toLowerCase()}`;
      priorityBadge.textContent = prio;

      const statusBadge = document.createElement('span');
      statusBadge.className = 'badge badge-status';
      statusBadge.textContent = (opp.status || 'queued').toUpperCase();

      badgesRow1.appendChild(recBadge);
      badgesRow1.appendChild(priorityBadge);
      badgesRow1.appendChild(statusBadge);

      // Badges Row 2: Stage B Recommendation & Score, Human Review Decision, Indicators
      const badgesRow2 = document.createElement('div');
      badgesRow2.className = 'card-badges-row-2';

      // Stage B Projection
      const stageBBadge = document.createElement('span');
      if (opp.stage_b && opp.stage_b.recommendation) {
        const bRec = opp.stage_b.recommendation.toLowerCase();
        const bScore = Number(opp.stage_b.suitability_score || 0).toFixed(1);
        stageBBadge.className = `badge badge-stage-b ${bRec}`;
        stageBBadge.textContent = `Stage B: ${opp.stage_b.recommendation.replace(/_/g, ' ').toUpperCase()} (${bScore})`;
      } else {
        stageBBadge.className = 'badge badge-stage-b';
        stageBBadge.textContent = 'Stage B: N/A';
      }
      badgesRow2.appendChild(stageBBadge);

      // Human Review Projection
      const humanBadge = document.createElement('span');
      if (opp.human_review && opp.human_review.decision) {
        const dec = opp.human_review.decision.toLowerCase();
        humanBadge.className = `badge badge-human ${dec}`;
        humanBadge.textContent = `HUMAN: ${dec.toUpperCase()}`;
      } else {
        humanBadge.className = 'badge badge-human unreviewed';
        humanBadge.textContent = 'HUMAN: UNREVIEWED';
      }
      badgesRow2.appendChild(humanBadge);

      // Stale / Blocker Indicators
      if (opp.stage_b && opp.stage_b.is_stale) {
        const staleIcon = document.createElement('span');
        staleIcon.className = 'card-indicator-icon';
        staleIcon.textContent = '⚠️';
        staleIcon.title = `Stage B assessment is stale: ${opp.stage_b.stale_reason || 'Re-evaluation required'}`;
        badgesRow2.appendChild(staleIcon);
      }

      if (opp.stage_b && opp.stage_b.critical_blockers && opp.stage_b.critical_blockers.length > 0) {
        const blockerIcon = document.createElement('span');
        blockerIcon.className = 'card-indicator-icon';
        blockerIcon.textContent = '🚫';
        blockerIcon.title = `Critical blocker: ${opp.stage_b.critical_blockers.join(', ')}`;
        badgesRow2.appendChild(blockerIcon);
      }

      card.appendChild(cardTop);
      card.appendChild(badgesRow1);
      card.appendChild(badgesRow2);

      // Selection Handlers
      const selectCard = () => {
        document.querySelectorAll('.queue-card').forEach(c => c.classList.remove('active'));
        card.classList.add('active');
        selectOpportunity(opp.id);
      };

      card.addEventListener('click', selectCard);
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          selectCard();
        }
      });

      el.queueCards.appendChild(card);
    });
  }

  // --- All Leads Inventory Views (Phase 6B) ---
  function setViewMode(mode) {
    state.viewMode = mode;

    if (el.tabModeQueue) el.tabModeQueue.classList.toggle('active', mode === 'queue');
    if (el.tabModeAll) el.tabModeAll.classList.toggle('active', mode === 'all');

    if (mode === 'queue') {
      if (el.queueControls) el.queueControls.style.display = 'flex';
      if (el.allJobsControls) el.allJobsControls.style.display = 'none';
      if (el.queueCards) el.queueCards.style.display = 'flex';
      if (el.allJobsCards) el.allJobsCards.style.display = 'none';
      if (el.allJobsLoadingState) el.allJobsLoadingState.style.display = 'none';
      if (el.allJobsEmptyState) el.allJobsEmptyState.style.display = 'none';
      applyFilters();
    } else {
      if (el.queueControls) el.queueControls.style.display = 'none';
      if (el.allJobsControls) el.allJobsControls.style.display = 'flex';
      if (el.queueCards) el.queueCards.style.display = 'none';
      if (el.queueEmptyState) el.queueEmptyState.style.display = 'none';
      if (el.allJobsCards) el.allJobsCards.style.display = 'flex';
      if (state.allJobs.length === 0) {
        loadAllJobs(1);
      }
    }
  }

  async function loadAllJobs(page = 1) {
    if (el.allJobsLoadingState) el.allJobsLoadingState.style.display = 'block';
    if (el.allJobsCards) el.allJobsCards.style.display = 'none';
    if (el.allJobsEmptyState) el.allJobsEmptyState.style.display = 'none';

    state.allJobsPage = page;

    try {
      const resp = await API.getAllOpportunities({
        page: state.allJobsPage,
        page_size: state.allJobsPageSize,
        q: state.allJobsFilters.q,
        stage_a: state.allJobsFilters.stage_a,
        stage_b: state.allJobsFilters.stage_b,
        human_review: state.allJobsFilters.human_review,
        sort: state.allJobsFilters.sort
      });

      state.allJobs = resp.items || [];
      state.allJobsTotal = resp.total || 0;
      state.allJobsTotalPages = resp.total_pages || 1;

      if (el.allJobsUniverseCount) {
        el.allJobsUniverseCount.textContent = state.allJobsTotal;
      }

      renderAllJobsPagination();
      renderAllJobsCards();
    } catch (err) {
      showToast(`Failed to load All Leads: ${err.message}`, 'error');
    } finally {
      if (el.allJobsLoadingState) el.allJobsLoadingState.style.display = 'none';
      if (el.allJobsCards) el.allJobsCards.style.display = 'flex';
    }
  }

  function renderAllJobsPagination() {
    const total = state.allJobsTotal;
    const page = state.allJobsPage;
    const totalPages = Math.max(state.allJobsTotalPages, 1);

    if (el.btnAllJobsPrev) el.btnAllJobsPrev.disabled = page <= 1;
    if (el.btnAllJobsNext) el.btnAllJobsNext.disabled = page >= totalPages;

    if (el.allJobsPaginationInfo) {
      el.allJobsPaginationInfo.textContent = `Page ${page} of ${totalPages} (${total} total)`;
    }
  }

  function renderAllJobsCards() {
    if (!el.allJobsCards) return;
    el.allJobsCards.innerHTML = '';

    if (state.allJobs.length === 0) {
      if (el.allJobsEmptyState) el.allJobsEmptyState.style.display = 'block';
      return;
    }
    if (el.allJobsEmptyState) el.allJobsEmptyState.style.display = 'none';

    state.allJobs.forEach(opp => {
      const card = document.createElement('div');
      const isSelected = state.selectedOpportunity && state.selectedOpportunity.id === opp.opportunity_id;
      card.className = `queue-card ${isSelected ? 'active' : ''}`;
      card.setAttribute('role', 'listitem');
      card.setAttribute('tabindex', '0');

      // Top Row: Rank Badges, Title + Company, Stage A Score
      const cardTop = document.createElement('div');
      cardTop.className = 'card-top';

      const rankGroup = document.createElement('div');
      rankGroup.style.display = 'flex';
      rankGroup.style.flexDirection = 'column';
      rankGroup.style.gap = '2px';

      if (opp.queue_position !== undefined && opp.queue_position !== null) {
        const qBadge = document.createElement('div');
        qBadge.className = 'card-rank-badge';
        qBadge.textContent = `#${opp.queue_position}`;
        qBadge.title = `Top-25 Queue Position: #${opp.queue_position}`;
        rankGroup.appendChild(qBadge);
      }

      if (opp.priority_rank !== undefined && opp.priority_rank !== null) {
        const pBadge = document.createElement('div');
        pBadge.className = 'badge badge-priority-rank';
        pBadge.textContent = `Priority rank #${opp.priority_rank}`;
        pBadge.title = `Global Priority Rank: #${opp.priority_rank}`;
        rankGroup.appendChild(pBadge);
      }

      cardTop.appendChild(rankGroup);

      const titleGroup = document.createElement('div');
      titleGroup.style.flex = '1';
      titleGroup.style.marginLeft = '8px';

      const titleEl = document.createElement('div');
      titleEl.className = 'card-title';
      titleEl.textContent = safeText(opp.job_title, 'Untitled Position');

      const companyEl = document.createElement('div');
      companyEl.className = 'card-company';
      companyEl.textContent = safeText(opp.company, 'Unknown Company');

      titleGroup.appendChild(titleEl);
      titleGroup.appendChild(companyEl);
      cardTop.appendChild(titleGroup);

      const scoreEl = document.createElement('div');
      scoreEl.className = 'card-score-badge';
      scoreEl.textContent = `${Number(opp.opportunity_score || 0).toFixed(1)}`;
      scoreEl.title = `Stage A Score: ${opp.opportunity_score} / 100`;
      cardTop.appendChild(scoreEl);

      // Badges Row 1: Stage A Recommendation, Remote Status, Source
      const badgesRow1 = document.createElement('div');
      badgesRow1.className = 'card-badges';

      const stageARec = (opp.recommendation || 'SKIP').toUpperCase();
      const recBadge = document.createElement('span');
      recBadge.className = `badge badge-rec ${stageARec.toLowerCase()}`;
      recBadge.textContent = `Stage A: ${stageARec}`;

      const sourceBadge = document.createElement('span');
      sourceBadge.className = 'badge badge-source';
      sourceBadge.textContent = (opp.source || 'ATS').toUpperCase();

      badgesRow1.appendChild(recBadge);
      badgesRow1.appendChild(sourceBadge);

      // Badges Row 2: Stage B State & Human Review State
      const badgesRow2 = document.createElement('div');
      badgesRow2.className = 'card-badges-row-2';

      const stageBBadge = document.createElement('span');
      if (opp.stage_b && opp.stage_b.recommendation) {
        const bRec = opp.stage_b.recommendation.toLowerCase();
        const bScore = Number(opp.stage_b.suitability_score || 0).toFixed(1);
        stageBBadge.className = `badge badge-stage-b ${bRec}`;
        stageBBadge.textContent = `Stage B: ${opp.stage_b.recommendation.replace(/_/g, ' ').toUpperCase()} (${bScore})`;
      } else {
        stageBBadge.className = 'badge badge-stage-b not-evaluated';
        stageBBadge.textContent = 'Stage B: Not evaluated';
      }
      badgesRow2.appendChild(stageBBadge);

      const humanBadge = document.createElement('span');
      if (opp.human_review && opp.human_review.current_decision) {
        const dec = opp.human_review.current_decision.toLowerCase();
        humanBadge.className = `badge badge-human ${dec}`;
        humanBadge.textContent = `HUMAN: ${dec.toUpperCase()}`;
      } else {
        humanBadge.className = 'badge badge-human unreviewed';
        humanBadge.textContent = 'HUMAN: UNREVIEWED';
      }
      badgesRow2.appendChild(humanBadge);

      if (opp.stage_b && opp.stage_b.is_stale) {
        const staleIcon = document.createElement('span');
        staleIcon.className = 'card-indicator-icon';
        staleIcon.textContent = '⚠️';
        staleIcon.title = `Stage B assessment is stale: ${opp.stage_b.stale_reason || 'Re-evaluation required'}`;
        badgesRow2.appendChild(staleIcon);
      }

      card.appendChild(cardTop);
      card.appendChild(badgesRow1);
      card.appendChild(badgesRow2);

      // Selection Handler
      const selectCard = () => {
        document.querySelectorAll('.queue-card').forEach(c => c.classList.remove('active'));
        card.classList.add('active');
        selectOpportunity(opp.opportunity_id);
      };

      card.addEventListener('click', selectCard);
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          selectCard();
        }
      });

      el.allJobsCards.appendChild(card);
    });
  }

  // --- Opportunity Detail Selection & Rendering ---
  async function selectOpportunity(opportunityId) {
    el.detailEmptyState.style.display = 'none';
    el.detailLoadingState.style.display = 'block';
    el.detailContent.style.display = 'none';

    try {
      // Fetch unified opportunity dossier (Phase 6B)
      const dossier = await API.getOpportunityDossier(opportunityId);
      state.selectedDossier = dossier;

      const job = dossier.job || dossier;
      const stageA = dossier.stage_a || {};
      const humanRev = dossier.human_review || {};

      const isReviewed = (humanRev.state && humanRev.state !== 'UNREVIEWED') || !!humanRev.current_decision;
      const humanReviewObj = isReviewed ? {
        decision: humanRev.current_decision || humanRev.state,
        current_decision: humanRev.current_decision,
        state: humanRev.state,
        sub_status: humanRev.sub_status,
        decision_reason: humanRev.decision_reason,
        notes: humanRev.notes,
        reviewer_identity: humanRev.reviewer_identity,
        decided_at: humanRev.decided_at
      } : null;

      const opp = {
        id: dossier.opportunity_id || dossier.id,
        source_document_id: job.source_document_id,
        job_title: job.job_title,
        company: job.company,
        location: job.location,
        remote_status: job.remote_status,
        salary_raw: job.salary_raw || job.salary,
        source: job.source,
        source_url: job.source_url,
        created_at: job.created_at || job.posted_at || job.collected_at,
        evaluated_at: stageA.evaluated_at || job.evaluated_at || job.posted_at,
        status: job.status || stageA.status || 'queued',
        queue_position: dossier.queue_position !== undefined
          ? dossier.queue_position
          : stageA.queue_position,
        priority_rank: dossier.priority_rank !== undefined
          ? dossier.priority_rank
          : stageA.priority_rank,
        opportunity_score: stageA.opportunity_score,
        recommendation: stageA.recommendation,
        priority: stageA.priority,
        recommendation_confidence: stageA.recommendation_confidence ?? stageA.confidence,
        stage_a: stageA,
        stage_b: dossier.stage_b,
        human_review: humanReviewObj
      };

      const docData = {
        document: {
          id: job.source_document_id,
          source_name: job.source_name || job.source,
          source: job.source,
          source_url: job.source_url,
          raw_content: job.raw_content || job.raw_description,
          created_at: job.created_at || job.collected_at || job.posted_at
        },
        evidence: stageA.supporting_evidence || stageA.evidence || []
      };

      state.selectedOpportunity = opp;
      state.selectedDoc = docData;
      state.selectedHumanReview = {
        opportunity_id: dossier.opportunity_id || dossier.id,
        current_decision: opp.human_review,
        history: humanRev.history || []
      };

      // Ancillary intelligence fetch with graceful fallback
      const [adaptiveData, historyData] = await Promise.allSettled([
        API.getAdaptiveIntelligence(opp.id),
        API.getOpportunityHistory(opp.id)
      ]);

      state.selectedAdaptive = adaptiveData.status === 'fulfilled' ? adaptiveData.value : null;
      state.selectedHistory = historyData.status === 'fulfilled' ? historyData.value : null;

      renderDetailHeaderAndKPIs(opp, state.selectedDoc);
      renderOperatorReviewCockpit(opp);
      renderSuitabilityTab(opp.stage_b);
      renderBlockersTab(opp.stage_b, state.selectedDoc);
      renderReviewHistoryTab(state.selectedHumanReview);
      renderTailoringTab();
      renderOverviewTab(state.selectedDoc);
      renderEvidenceTab(state.selectedDoc);
      renderAdaptiveTab(state.selectedAdaptive);
      renderHistoryTab(state.selectedHistory);

      el.detailLoadingState.style.display = 'none';
      el.detailContent.style.display = 'flex';
    } catch (err) {
      showToast(err.message, 'error');
      el.detailLoadingState.style.display = 'none';
      el.detailEmptyState.style.display = 'block';
    }
  }

  function renderDetailHeaderAndKPIs(opp, docData) {
    if (el.detailQueueRankBadge) {
      if (opp.queue_position !== undefined && opp.queue_position !== null) {
        el.detailQueueRankBadge.textContent = `#${opp.queue_position}`;
        el.detailQueueRankBadge.title = `Top-25 Queue Position: #${opp.queue_position}`;
        el.detailQueueRankBadge.style.display = 'inline-flex';
      } else {
        el.detailQueueRankBadge.style.display = 'none';
      }
    }

    if (el.detailPriorityRankBadge) {
      if (opp.priority_rank !== undefined && opp.priority_rank !== null) {
        el.detailPriorityRankBadge.textContent = `Priority rank #${opp.priority_rank}`;
        el.detailPriorityRankBadge.title = `Global Priority Rank: #${opp.priority_rank}`;
        el.detailPriorityRankBadge.style.display = 'inline-flex';
      } else {
        el.detailPriorityRankBadge.style.display = 'none';
      }
    }

    el.detailTitle.textContent = safeText(opp.job_title, 'Untitled Position');
    el.detailCompany.textContent = safeText(opp.company, 'Unknown Company');
    el.detailIdTag.textContent = `ID: ${opp.id.substring(0, 8)}...`;
    el.detailStatusBadge.textContent = (opp.status || 'QUEUED').toUpperCase();

    if (opp.evaluated_at) {
      el.detailEvaluatedDate.textContent = `Evaluated: ${new Date(opp.evaluated_at).toLocaleString()}`;
    } else {
      el.detailEvaluatedDate.textContent = 'Evaluated: --';
    }

    if (docData && docData.document) {
      const source = docData.document.source_name || docData.document.source || 'ATS';
      el.detailSourceBadge.textContent = source.toUpperCase();
      if (docData.document.source_url) {
        el.btnOpenSourceUrl.href = docData.document.source_url;
        el.btnOpenSourceUrl.style.display = 'inline-flex';
      } else {
        el.btnOpenSourceUrl.style.display = 'none';
      }
    } else {
      el.detailSourceBadge.textContent = 'ATS';
      el.btnOpenSourceUrl.style.display = 'none';
    }

    // --- Pillar 1: Stage A Job Relevance KPI ---
    const scoreA = Number(opp.opportunity_score || opp.stage_a?.opportunity_score || 0);
    el.detailScoreValue.textContent = scoreA.toFixed(1);

    const prio = (opp.stage_a?.priority || opp.priority || 'LOW').toUpperCase();
    el.detailPriorityBadge.className = `badge badge-priority ${prio.toLowerCase()}`;
    el.detailPriorityBadge.textContent = prio;

    const stageARec = (opp.stage_a?.recommendation || opp.recommendation || 'SKIP').toUpperCase();
    el.detailRecommendationBadge.className = `badge badge-rec badge-lg ${stageARec.toLowerCase()}`;
    el.detailRecommendationBadge.textContent = stageARec;

    const confA = opp.recommendation_confidence !== undefined ? opp.recommendation_confidence : (opp.stage_a?.recommendation_confidence ?? 1.0);
    el.detailConfidenceValue.textContent = Number(confA).toFixed(2);

    // --- Pillar 2: Stage B Candidate Suitability KPI ---
    if (opp.stage_b && opp.stage_b.suitability_score !== undefined) {
      const scoreB = Number(opp.stage_b.suitability_score || 0);
      el.detailSuitabilityScoreValue.textContent = scoreB.toFixed(1);

      const bRec = (opp.stage_b.recommendation || 'REVIEW').toLowerCase();
      el.detailSuitabilityRecommendationBadge.className = `badge badge-stage-b badge-lg ${bRec}`;
      el.detailSuitabilityRecommendationBadge.textContent = opp.stage_b.recommendation.replace(/_/g, ' ').toUpperCase();

      const confB = opp.stage_b.confidence !== undefined ? opp.stage_b.confidence : 1.0;
      el.detailSuitabilityConfidenceValue.textContent = Number(confB).toFixed(2);

      if (opp.stage_b.is_stale) {
        el.detailSuitabilityStaleBadge.className = 'badge badge-freshness stale';
        el.detailSuitabilityStaleBadge.textContent = '⚠️ STALE';
        el.detailSuitabilityStaleBadge.title = opp.stage_b.stale_reason || 'Re-evaluation required';
      } else {
        el.detailSuitabilityStaleBadge.className = 'badge badge-freshness fresh';
        el.detailSuitabilityStaleBadge.textContent = 'FRESH';
        el.detailSuitabilityStaleBadge.title = 'Assessment current with job content';
      }
    } else {
      el.detailSuitabilityScoreValue.textContent = '--';
      el.detailSuitabilityRecommendationBadge.className = 'badge badge-stage-b badge-lg not-evaluated';
      el.detailSuitabilityRecommendationBadge.textContent = 'Stage B: Not evaluated';
      el.detailSuitabilityConfidenceValue.textContent = '--';
      el.detailSuitabilityStaleBadge.className = 'badge badge-freshness';
      el.detailSuitabilityStaleBadge.textContent = 'N/A';
    }

    // --- Pillar 3: Human Review Decision KPI ---
    const currDecision = opp.human_review?.decision || state.selectedHumanReview?.current_decision?.decision;
    const currSubStatus = opp.human_review?.sub_status || state.selectedHumanReview?.current_decision?.sub_status;
    const currDecidedAt = opp.human_review?.decided_at || state.selectedHumanReview?.current_decision?.decided_at;

    if (currDecision) {
      const dec = currDecision.toLowerCase();
      el.detailHumanDecisionBadge.className = `badge badge-human badge-lg ${dec}`;
      el.detailHumanDecisionBadge.textContent = dec.toUpperCase();

      el.detailHumanSubStatusBadge.style.display = 'inline-flex';
      el.detailHumanSubStatusBadge.textContent = currSubStatus || dec.toUpperCase();

      if (currDecidedAt) {
        el.detailHumanDecidedAt.textContent = `Decided: ${new Date(currDecidedAt).toLocaleString()}`;
      } else {
        el.detailHumanDecidedAt.textContent = 'Decision recorded';
      }
    } else {
      el.detailHumanDecisionBadge.className = 'badge badge-human badge-lg unreviewed';
      el.detailHumanDecisionBadge.textContent = 'UNREVIEWED';
      el.detailHumanSubStatusBadge.style.display = 'none';
      el.detailHumanDecidedAt.textContent = 'Awaiting operator review';
    }

    // Quarantined legacy buttons stay hidden in Phase 4C Operator Review
    el.btnActionApprove.style.display = 'none';
    el.btnActionReject.style.display = 'none';
    el.btnActionHold.style.display = 'none';
    el.btnActionDraftSubmit.style.display = 'none';
    el.btnActionResponse.style.display = 'none';
    el.btnActionInterview.style.display = 'none';
    el.btnActionOffer.style.display = 'none';
    el.btnActionWon.style.display = 'none';
    el.btnActionPostReject.style.display = 'none';
    el.btnActionWithdraw.style.display = 'none';
  }

  // --- Operator Review Cockpit Rendering ---
  function renderOperatorReviewCockpit(opp) {
    const stageB = opp.stage_b;

    // 1. Stale Assessment Banner
    if (stageB && stageB.is_stale) {
      el.staleStageBAlert.style.display = 'flex';
      el.staleStageBMessage.textContent = `This suitability assessment is stale (${stageB.stale_reason || 'Job content or profile modified'}). Re-evaluation is required before recording a review decision.`;
      el.btnSubmitDecision.disabled = true;
      el.btnSubmitDecision.title = 'Cannot submit decision: Stage B assessment is stale.';
    } else {
      el.staleStageBAlert.style.display = 'none';
      el.btnSubmitDecision.disabled = false;
      el.btnSubmitDecision.title = '';
    }

    // 2. Critical Blocker Banner
    if (stageB && stageB.critical_blockers && stageB.critical_blockers.length > 0) {
      el.dealBreakerAlert.style.display = 'flex';
      el.dealBreakerMessage.textContent = `Hard deal-breaker detected: ${stageB.critical_blockers.join('; ')}`;
    } else {
      el.dealBreakerAlert.style.display = 'none';
    }

    // 3. Current Decision Badge
    const currDecision = opp.human_review?.decision || state.selectedHumanReview?.current_decision?.decision;
    if (currDecision) {
      const dec = currDecision.toLowerCase();
      el.cockpitDecisionBadge.className = `badge badge-human badge-lg ${dec}`;
      el.cockpitDecisionBadge.textContent = dec.toUpperCase();
      setDecision(dec);
    } else {
      el.cockpitDecisionBadge.className = 'badge badge-human badge-lg unreviewed';
      el.cockpitDecisionBadge.textContent = 'UNREVIEWED';
      setDecision('yes');
    }

    // 4. Form inputs population
    const currReason = opp.human_review?.decision_reason || state.selectedHumanReview?.current_decision?.decision_reason || '';
    const currNotes = opp.human_review?.notes || state.selectedHumanReview?.current_decision?.notes || '';
    const currReviewer = opp.human_review?.reviewer_identity || state.selectedHumanReview?.current_decision?.reviewer_identity || 'Operator';

    el.inputDecisionReason.value = currReason;
    el.inputDecisionNotes.value = currNotes;
    el.inputReviewerIdentity.value = currReviewer;

    if (opp.human_review?.sub_status) {
      el.selectSubStatus.value = opp.human_review.sub_status;
    }

    // 5. Suitability Summary
    el.reviewSuitabilitySummary.textContent = stageB?.summary || 'Candidate suitability assessment not available.';

    // 6. Positive Fit Badges
    el.reviewPositiveBadges.innerHTML = '';
    const badges = stageB?.badges || [];
    if (badges.length > 0) {
      badges.forEach(b => {
        const span = document.createElement('span');
        span.className = 'fit-badge';
        span.textContent = `★ ${b.replace(/_/g, ' ')}`;
        el.reviewPositiveBadges.appendChild(span);
      });
    } else {
      const span = document.createElement('span');
      span.className = 'text-muted';
      span.textContent = 'No positive badges assigned.';
      el.reviewPositiveBadges.appendChild(span);
    }

    // 7. Top Review Reasons
    el.reviewTopReasons.innerHTML = '';
    const reasons = stageB?.review_reasons || [];
    if (reasons.length > 0) {
      reasons.slice(0, 4).forEach(r => {
        const li = document.createElement('li');
        li.textContent = r;
        el.reviewTopReasons.appendChild(li);
      });
    } else {
      const li = document.createElement('li');
      li.className = 'text-muted';
      li.textContent = 'No qualitative review reasons noted.';
      el.reviewTopReasons.appendChild(li);
    }
  }

  // --- Set Selected Decision Option in UI ---
  function setDecision(decision) {
    state.selectedDecision = decision;

    el.btnSelectYes.classList.toggle('active', decision === 'yes');
    el.btnSelectMaybe.classList.toggle('active', decision === 'maybe');
    el.btnSelectNo.classList.toggle('active', decision === 'no');

    // Populate Sub-Status Dropdown
    el.selectSubStatus.innerHTML = '';
    const options = SUB_STATUS_OPTIONS[decision] || [];
    options.forEach(opt => {
      const o = document.createElement('option');
      o.value = opt.value;
      o.textContent = opt.label;
      el.selectSubStatus.appendChild(o);
    });

    // Update button text and styling
    if (decision === 'yes') {
      el.btnSubmitDecision.className = 'btn btn-primary btn-record-decision';
      el.decisionSubmitText.textContent = 'Record Decision: YES (Proceed to Tailoring)';
    } else if (decision === 'maybe') {
      el.btnSubmitDecision.className = 'btn btn-secondary btn-record-decision';
      el.decisionSubmitText.textContent = 'Record Decision: MAYBE (Needs Info / Defer)';
    } else if (decision === 'no') {
      el.btnSubmitDecision.className = 'btn btn-reject btn-record-decision';
      el.decisionSubmitText.textContent = 'Record Decision: NO (Reject Opportunity)';
    }
  }

  // --- Stage B Suitability Tab Rendering ---
  function renderSuitabilityTab(stageB) {
    if (!stageB) {
      el.suitProfileVersionBadge.textContent = 'Profile: v1.2.0';
      el.suitEvaluatorVersionBadge.textContent = 'Evaluator: N/A';
      el.suitabilityDimensionsGrid.innerHTML = `
        <div class="empty-state-notice" style="grid-column: 1 / -1; padding: 32px 16px; text-align: center; color: var(--text-secondary);">
          <div style="font-size: 28px; margin-bottom: 8px;">⏳</div>
          <h4 style="color: var(--text-primary); margin-bottom: 4px;">Stage B: Not evaluated</h4>
          <p style="font-size: 13px;">Candidate suitability assessment has not been evaluated for this opportunity.</p>
        </div>
      `;
      el.suitabilityBadgesFull.innerHTML = '<span class="text-muted">Stage B: Not evaluated</span>';
      el.suitabilityReviewReasonsList.innerHTML = '<li class="text-muted">Stage B: Not evaluated</li>';
      return;
    }

    el.suitProfileVersionBadge.textContent = `Profile: ${stageB?.candidate_profile_version || 'v1.0.0'}`;
    el.suitEvaluatorVersionBadge.textContent = `Evaluator: ${stageB?.evaluator_version || 'v1.0.0'}`;

    // Dimensions Grid
    el.suitabilityDimensionsGrid.innerHTML = '';
    const dims = stageB?.dimensions || [];
    if (dims.length > 0) {
      dims.forEach(dim => {
        const card = document.createElement('div');
        card.className = 'dimension-card';

        const headerRow = document.createElement('div');
        headerRow.className = 'dimension-header-row';

        const titleSpan = document.createElement('span');
        titleSpan.className = 'dimension-title-text';
        titleSpan.textContent = dim.dimension.replace(/_/g, ' ').toUpperCase();

        const weightSpan = document.createElement('span');
        weightSpan.className = 'dimension-weight-tag';
        weightSpan.textContent = `Weight: ${(dim.weight * 100).toFixed(0)}%`;

        headerRow.appendChild(titleSpan);
        headerRow.appendChild(weightSpan);

        const scoreRow = document.createElement('div');
        scoreRow.className = 'dimension-score-row';

        const scoreNum = document.createElement('span');
        scoreNum.className = 'dimension-score-num';
        scoreNum.textContent = `${Number(dim.score || 0).toFixed(1)} / 100`;

        const stateTag = document.createElement('span');
        const stateKey = (dim.evidence_state || 'unknown').toLowerCase();
        stateTag.className = `evidence-state-tag ${stateKey}`;
        stateTag.textContent = dim.evidence_state || 'UNKNOWN';

        scoreRow.appendChild(scoreNum);
        scoreRow.appendChild(stateTag);

        const barBg = document.createElement('div');
        barBg.className = 'dimension-bar-bg';
        const barFill = document.createElement('div');
        barFill.className = 'dimension-bar-fill';
        barFill.style.width = `${Math.min(Math.max(dim.score || 0, 0), 100)}%`;
        barBg.appendChild(barFill);

        const summaryText = document.createElement('p');
        summaryText.className = 'dimension-summary-text';
        summaryText.textContent = dim.summary || 'No summary available for dimension.';

        card.appendChild(headerRow);
        card.appendChild(scoreRow);
        card.appendChild(barBg);
        card.appendChild(summaryText);

        el.suitabilityDimensionsGrid.appendChild(card);
      });
    } else {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No dimension breakdown available for this opportunity.';
      el.suitabilityDimensionsGrid.appendChild(p);
    }

    // Full Positive Highlights & Badges
    el.suitabilityBadgesFull.innerHTML = '';
    const badges = stageB?.badges || [];
    if (badges.length > 0) {
      badges.forEach(b => {
        const span = document.createElement('span');
        span.className = 'fit-badge';
        span.textContent = `★ ${b.replace(/_/g, ' ')}`;
        el.suitabilityBadgesFull.appendChild(span);
      });
    } else {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No positive badges recorded.';
      el.suitabilityBadgesFull.appendChild(p);
    }

    // Review Reasons List
    el.suitabilityReviewReasonsList.innerHTML = '';
    const reasons = stageB?.review_reasons || [];
    if (reasons.length > 0) {
      reasons.forEach(r => {
        const li = document.createElement('li');
        li.textContent = r;
        el.suitabilityReviewReasonsList.appendChild(li);
      });
    } else {
      const li = document.createElement('li');
      li.className = 'text-muted';
      li.textContent = 'No review reasons recorded.';
      el.suitabilityReviewReasonsList.appendChild(li);
    }
  }

  // --- Blockers & Gaps Tab Rendering ---
  function renderBlockersTab(stageB, docData) {
    // 1. Critical Hard Blockers
    el.blockersHardList.innerHTML = '';
    const blockers = stageB?.critical_blockers || [];
    if (blockers.length > 0) {
      blockers.forEach(b => {
        const item = document.createElement('div');
        item.className = 'blocker-item hard';
        item.innerHTML = `<span>🚫</span><span><strong>Critical Hard Blocker:</strong> ${b}</span>`;
        el.blockersHardList.appendChild(item);
      });
    } else {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = '✓ No hard deal-breakers detected. Opportunity aligns with candidate primary profile boundaries.';
      el.blockersHardList.appendChild(p);
    }

    // 2. Learnable Tool Gaps
    el.blockersToolGapsList.innerHTML = '';
    const toolGapItem = document.createElement('div');
    toolGapItem.className = 'blocker-item tool';
    toolGapItem.innerHTML = `<span>🛠</span><span><strong>Learnable Tooling Policy:</strong> Tools such as HubSpot, Lemlist, Apollo, and LinkedIn Sales Navigator are classified by the suitability evaluator as learnable tool gaps. They do not constitute hard blockers for marketing, growth, or SEO roles.</span>`;
    el.blockersToolGapsList.appendChild(toolGapItem);
  }

  // --- Decision History Tab Rendering ---
  function renderReviewHistoryTab(humanReviewData) {
    el.humanReviewTimeline.innerHTML = '';

    const currentDec = humanReviewData?.current_decision;
    if (currentDec) {
      const dec = currentDec.decision.toLowerCase();
      el.historyCurrentDecisionBadge.className = `badge badge-human ${dec}`;
      el.historyCurrentDecisionBadge.textContent = `CURRENT: ${dec.toUpperCase()}`;
    } else {
      el.historyCurrentDecisionBadge.className = 'badge badge-human unreviewed';
      el.historyCurrentDecisionBadge.textContent = 'CURRENT: UNREVIEWED';
    }

    const historyEvents = humanReviewData?.history || [];
    if (historyEvents.length > 0) {
      historyEvents.forEach(evt => {
        const card = document.createElement('div');
        card.className = 'history-card';

        const header = document.createElement('div');
        header.className = 'history-card-header';

        const tag = document.createElement('span');
        const dec = evt.decision.toLowerCase();
        tag.className = `badge badge-human ${dec}`;
        tag.textContent = evt.decision.toUpperCase();

        const time = document.createElement('span');
        time.className = 'history-time';
        time.textContent = evt.decided_at ? new Date(evt.decided_at).toLocaleString() : '--';

        header.appendChild(tag);
        header.appendChild(time);

        const metaRow = document.createElement('div');
        metaRow.className = 'history-meta-row';
        metaRow.innerHTML = `<span>Reviewer: <strong>${evt.reviewer_identity || 'Operator'}</strong></span> • <span>Sub-Status: <code>${evt.sub_status}</code></span>`;

        card.appendChild(header);
        card.appendChild(metaRow);

        if (evt.decision_reason) {
          const reasonBox = document.createElement('div');
          reasonBox.className = 'history-reason-text';
          reasonBox.textContent = `Reason: ${evt.decision_reason}`;
          card.appendChild(reasonBox);
        }

        if (evt.notes) {
          const notesBox = document.createElement('div');
          notesBox.style.fontSize = '12px';
          notesBox.style.color = 'var(--text-secondary)';
          notesBox.textContent = `Notes: ${evt.notes}`;
          card.appendChild(notesBox);
        }

        // Snapshots strip
        const snapshotStrip = document.createElement('div');
        snapshotStrip.className = 'snapshot-strip';
        snapshotStrip.textContent = `Snapshots — Stage A: ${evt.stage_a_recommendation_snapshot} (${Number(evt.stage_a_score_snapshot).toFixed(1)}) | Stage B: ${evt.stage_b_recommendation_snapshot} (${Number(evt.stage_b_suitability_score_snapshot).toFixed(1)}) | Profile: ${evt.candidate_profile_version} | Evaluator: ${evt.evaluator_version}`;
        card.appendChild(snapshotStrip);

        el.humanReviewTimeline.appendChild(card);
      });
    } else {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No human review decisions have been recorded for this opportunity yet. Record a decision using the Operator Review cockpit.';
      el.humanReviewTimeline.appendChild(p);
    }
  }

  // --- Render Tailoring Preparation Tab (Phase 4D) ---
  async function renderTailoringTab() {
    if (!state.selectedOpportunity) return;
    const opp = state.selectedOpportunity;
    const oppId = opp.id;

    // Check Gating conditions
    const humanRev = opp.human_review || state.selectedHumanReview?.current_decision;
    const stageB = opp.stage_b;

    // Condition 1: Human YES with ready_for_tailoring
    if (!humanRev || !humanRev.decision || humanRev.decision.toLowerCase() !== 'yes') {
      el.tailoringLockoutBanner.style.display = 'flex';
      el.tailoringLockoutTitle.textContent = 'TAILORING PREPARATION UNAVAILABLE';
      const dec = humanRev && humanRev.decision ? humanRev.decision.toUpperCase() : 'UNREVIEWED';
      el.tailoringLockoutMessage.textContent = `Tailoring preparation requires an explicit Human YES decision. Current status is ${dec}. Record a YES decision in the Operator Review cockpit first.`;
      el.tailoringContentContainer.style.display = 'none';
      return;
    }

    if (humanRev.sub_status !== 'ready_for_tailoring') {
      el.tailoringLockoutBanner.style.display = 'flex';
      el.tailoringLockoutTitle.textContent = 'TAILORING PREPARATION UNAVAILABLE';
      el.tailoringLockoutMessage.textContent = `Tailoring preparation requires sub-status READY_FOR_TAILORING. Current sub-status is ${humanRev.sub_status}.`;
      el.tailoringContentContainer.style.display = 'none';
      return;
    }

    // Condition 2: Stage B freshness
    if (stageB && stageB.is_stale) {
      el.tailoringLockoutBanner.style.display = 'flex';
      el.tailoringLockoutTitle.textContent = 'STALE STAGE B ASSESSMENT';
      el.tailoringLockoutMessage.textContent = 'Cannot synthesize tailoring: Stage B suitability assessment is stale. Re-evaluation is required before tailoring preparation can be generated.';
      el.tailoringContentContainer.style.display = 'none';
      return;
    }

    // Fetch synthesis from API
    try {
      el.tailoringLockoutBanner.style.display = 'none';
      const synthesis = await API.getTailoringSynthesis(oppId);
      renderTailoringContent(synthesis);
    } catch (err) {
      el.tailoringLockoutBanner.style.display = 'flex';
      el.tailoringLockoutTitle.textContent = 'TAILORING SYNTHESIS NOTICE';
      el.tailoringLockoutMessage.textContent = err.message || 'Failed to retrieve tailoring synthesis.';
      el.tailoringContentContainer.style.display = 'none';
    }
  }

  function renderTailoringContent(synthesis) {
    el.tailoringLockoutBanner.style.display = 'none';
    el.tailoringContentContainer.style.display = 'block';

    // Metadata
    el.tailoringRoleArchetype.textContent = synthesis.target_role_archetype || '--';
    el.tailoringProfileVer.textContent = synthesis.candidate_profile_version || 'v1.2';
    el.tailoringSynthVer.textContent = synthesis.synthesis_version || 'v1.0';
    el.tailoringConfidence.textContent = `${Math.round((synthesis.confidence_score || 0.9) * 100)}%`;

    // Positioning
    el.tailoringHeadline.textContent = synthesis.tailored_headline || '--';
    el.tailoringPitch.textContent = synthesis.positioning_pitch || '--';
    el.tailoringSummary.textContent = synthesis.professional_summary || '--';

    // Grounded Bullets
    el.tailoringBulletsList.innerHTML = '';
    (synthesis.grounded_bullets || []).forEach(b => {
      const card = document.createElement('div');
      card.className = 'grounded-bullet-card';

      const mainText = document.createElement('div');
      mainText.className = 'bullet-text-main';
      mainText.textContent = `• ${b.bullet_text}`;

      const metaRow = document.createElement('div');
      metaRow.className = 'bullet-meta-row';
      metaRow.innerHTML = `<span class="bullet-target-cap">${b.target_capability}</span> <span class="badge badge-sm badge-success">${b.evidence_state.toUpperCase()}</span> <span class="bullet-safety-rationale">${b.safety_rationale}</span>`;

      card.appendChild(mainText);
      card.appendChild(metaRow);
      el.tailoringBulletsList.appendChild(card);
    });

    // Demonstrated Skills
    el.tailoringDemonstratedSkills.innerHTML = '';
    (synthesis.demonstrated_skills || []).forEach(skill => {
      const span = document.createElement('span');
      span.className = 'badge badge-primary';
      span.textContent = skill;
      el.tailoringDemonstratedSkills.appendChild(span);
    });

    // Learnable Tool Gaps
    el.tailoringLearnableGaps.innerHTML = '';
    (synthesis.learnable_tool_gaps || []).forEach(tool => {
      const span = document.createElement('span');
      span.className = 'badge';
      span.textContent = `🛠 ${tool}`;
      el.tailoringLearnableGaps.appendChild(span);
    });

    // Prohibited Claims
    el.tailoringProhibitedClaims.innerHTML = '';
    (synthesis.prohibited_claims || []).forEach(claim => {
      const li = document.createElement('li');
      li.textContent = claim;
      el.tailoringProhibitedClaims.appendChild(li);
    });

    // Credential & Unknowns
    el.tailoringCredentialNote.innerHTML = (synthesis.credential_considerations || []).map(c => `<div>• ${c}</div>`).join('') || '--';
    el.tailoringUnknownsNote.innerHTML = (synthesis.explicit_unknowns || []).map(u => `<div>• ${u}</div>`).join('') || '--';

    // Interview Prep
    el.tailoringTalkingPoints.innerHTML = '';
    (synthesis.talking_points || []).forEach(tp => {
      const li = document.createElement('li');
      li.textContent = tp;
      el.tailoringTalkingPoints.appendChild(li);
    });

    el.tailoringCandidateQuestions.innerHTML = '';
    (synthesis.likely_interview_questions || []).forEach(q => {
      const li = document.createElement('li');
      li.textContent = q;
      el.tailoringCandidateQuestions.appendChild(li);
    });

    el.tailoringEmployerQuestions.innerHTML = '';
    (synthesis.candidate_questions_for_employer || []).forEach(q => {
      const li = document.createElement('li');
      li.textContent = q;
      el.tailoringEmployerQuestions.appendChild(li);
    });

    // Cover Letter Themes
    const cl = synthesis.cover_letter_themes;
    if (cl) {
      el.tailoringClSalutation.textContent = cl.salutation || '--';
      el.tailoringClOpening.textContent = cl.opening || '--';
      el.tailoringClThemes.innerHTML = '';
      (cl.alignment_themes || []).forEach(theme => {
        const li = document.createElement('li');
        li.textContent = theme;
        el.tailoringClThemes.appendChild(li);
      });
      el.tailoringClClosing.textContent = cl.closing || '--';
    }

    // Traceability Matrix Table
    el.tailoringTraceabilityBody.innerHTML = '';
    (synthesis.traceability_matrix || []).forEach(row => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><strong>${row.job_requirement}</strong><br><small class="text-muted">${row.job_evidence_supporting_text}</small></td>
        <td><code>${row.candidate_fact_source}</code></td>
        <td><span style="color: #34d399;">✓ ${row.allowed_claim}</span></td>
        <td><span style="color: #f87171;">✕ ${row.disallowed_claim}</span></td>
      `;
      el.tailoringTraceabilityBody.appendChild(tr);
    });
  }

  // --- Execute Human Review Decision Recording ---
  async function executeHumanDecision() {
    if (!state.selectedOpportunity || state.isSubmittingDecision) return;
    const oppId = state.selectedOpportunity.id;
    const opp = state.selectedOpportunity;

    // Safety guard: if Stage B is stale, alert and do not submit
    if (opp.stage_b && opp.stage_b.is_stale) {
      showToast('Cannot submit review: Stage B suitability assessment is stale. Re-evaluation required.', 'error');
      return;
    }

    const payload = {
      decision: state.selectedDecision,
      sub_status: el.selectSubStatus.value,
      decision_reason: el.inputDecisionReason.value.trim(),
      notes: el.inputDecisionNotes.value.trim(),
      reviewer_identity: el.inputReviewerIdentity.value.trim() || 'Operator'
    };

    state.isSubmittingDecision = true;
    el.btnSubmitDecision.disabled = true;
    el.decisionSubmitSpinner.style.display = 'inline-block';
    el.decisionSubmitText.textContent = 'Recording Decision...';

    try {
      const savedReview = await API.recordHumanReview(oppId, payload);
      showToast(`Decision recorded: ${payload.decision.toUpperCase()} (${payload.sub_status}) — Ready for tailoring preparation (Application air-gapped)`, 'success');

      // Refresh live queue and opportunity detail
      await loadQueue();
      await selectOpportunity(oppId);
    } catch (err) {
      showToast(err.message || 'Failed to record human review decision.', 'error');
    } finally {
      state.isSubmittingDecision = false;
      el.btnSubmitDecision.disabled = false;
      el.decisionSubmitSpinner.style.display = 'none';
      el.decisionSubmitText.textContent = 'Record Human Decision';
    }
  }

  function renderOverviewTab(docData) {
    if (!docData || !docData.document) {
      el.docIdDisplay.textContent = 'Unavailable';
      el.docCollectedDate.textContent = '--';
      el.docRawContent.textContent = 'Raw job description not available for this record.';
      return;
    }
    const doc = docData.document;
    el.docIdDisplay.textContent = doc.id;
    el.docCollectedDate.textContent = doc.collected_at ? new Date(doc.collected_at).toLocaleString() : '--';
    el.docRawContent.textContent = doc.raw_content || 'No text content found in document.';
  }

  function renderEvidenceTab(docData) {
    el.evidenceList.innerHTML = '';
    if (!docData || !docData.evidence || docData.evidence.length === 0) {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No extracted evidence records linked to this document.';
      el.evidenceList.appendChild(p);
      return;
    }

    docData.evidence.forEach(item => {
      const card = document.createElement('div');
      card.className = 'evidence-card';

      const header = document.createElement('div');
      header.className = 'evidence-header';

      const cat = document.createElement('span');
      cat.className = 'evidence-category';
      cat.textContent = item.category || 'SKILL';

      const conf = document.createElement('span');
      conf.className = 'evidence-confidence';
      conf.textContent = `Confidence: ${(Number(item.confidence || 1.0) * 100).toFixed(0)}%`;

      header.appendChild(cat);
      header.appendChild(conf);

      const val = document.createElement('div');
      val.className = 'evidence-value';
      val.textContent = item.capability_name || item.extracted_value || 'Capability';

      card.appendChild(header);
      card.appendChild(val);

      if (item.supporting_text) {
        const text = document.createElement('div');
        text.className = 'evidence-text';
        text.textContent = `"${item.supporting_text}"`;
        card.appendChild(text);
      }

      el.evidenceList.appendChild(card);
    });
  }

  function renderAdaptiveTab(adaptive) {
    el.appliedSignalsList.innerHTML = '';

    if (!adaptive) {
      el.adaptiveBaseScore.textContent = '--';
      el.adaptiveAdjScore.textContent = '--';
      el.adaptiveFinalScore.textContent = '--';
      el.adaptiveReliabilityBadge.textContent = 'UNAVAILABLE';
      el.adaptiveExplanation.textContent = 'Adaptive intelligence signals not calculated for this record.';
      return;
    }

    el.adaptiveBaseScore.textContent = Number(adaptive.base_score || 0).toFixed(1);
    const adj = Number(adaptive.historical_adjustment || 0);
    el.adaptiveAdjScore.textContent = `${adj >= 0 ? '+' : ''}${adj.toFixed(1)}`;
    el.adaptiveFinalScore.textContent = Number(adaptive.adaptive_score || 0).toFixed(1);

    el.adaptiveReliabilityBadge.className = 'badge';
    el.adaptiveReliabilityBadge.textContent = (adaptive.reliability || 'ESTIMATED').toUpperCase();
    el.adaptiveExplanation.textContent = adaptive.explanation || 'Score computed with empirical conversion signals.';

    const signals = adaptive.applied_signals || [];
    if (signals.length === 0) {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No adjustment signals applied to this opportunity.';
      el.appliedSignalsList.appendChild(p);
      return;
    }

    signals.forEach(sig => {
      const card = document.createElement('div');
      card.className = 'signal-card';

      const info = document.createElement('div');
      info.className = 'signal-info';

      const key = document.createElement('span');
      key.className = 'signal-key';
      key.textContent = sig.signal_key;

      const desc = document.createElement('span');
      desc.className = 'signal-desc';
      desc.textContent = sig.description || '';

      info.appendChild(key);
      info.appendChild(desc);

      const delta = Number(sig.score_delta || 0);
      const adjEl = document.createElement('span');
      adjEl.className = `signal-adj ${delta >= 0 ? 'pos' : 'neg'}`;
      adjEl.textContent = `${delta >= 0 ? '+' : ''}${delta.toFixed(1)}`;

      card.appendChild(info);
      card.appendChild(adjEl);
      el.appliedSignalsList.appendChild(card);
    });
  }

  function renderHistoryTab(history) {
    el.eventTimeline.innerHTML = '';

    if (!history || !history.outcome) {
      el.outcomeStatusBadge.textContent = 'UNKNOWN';
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No historical outcome lifecycle events recorded.';
      el.eventTimeline.appendChild(p);
      return;
    }

    const currentStatus = history.outcome.current_status || 'SELECTED';
    el.outcomeStatusBadge.className = 'badge';
    el.outcomeStatusBadge.textContent = currentStatus.toUpperCase();

    const events = history.events || [];
    if (events.length === 0) {
      const p = document.createElement('p');
      p.className = 'text-muted';
      p.textContent = 'No event audit trail items found.';
      el.eventTimeline.appendChild(p);
      return;
    }

    events.forEach(evt => {
      const item = document.createElement('div');
      item.className = 'timeline-item';

      const header = document.createElement('div');
      header.className = 'timeline-header';

      const type = document.createElement('span');
      type.className = 'timeline-event-type';
      type.textContent = (evt.event_type || 'EVENT').toUpperCase();

      const time = document.createElement('span');
      time.className = 'timeline-time';
      time.textContent = evt.occurred_at ? new Date(evt.occurred_at).toLocaleString() : '--';

      header.appendChild(type);
      header.appendChild(time);
      item.appendChild(header);

      if (evt.reason) {
        const reason = document.createElement('div');
        reason.className = 'timeline-reason';
        reason.textContent = `Reason: ${evt.reason}`;
        item.appendChild(reason);
      }

      if (evt.metadata && Object.keys(evt.metadata).length > 0) {
        const metaStr = JSON.stringify(evt.metadata);
        if (metaStr !== '{}') {
          const meta = document.createElement('div');
          meta.className = 'timeline-reason';
          meta.textContent = `Metadata: ${metaStr}`;
          item.appendChild(meta);
        }
      }

      el.eventTimeline.appendChild(item);
    });
  }

  // --- Pipeline Conversion Analytics Rendering (Phase 5B) ---
  async function renderAnalyticsTab() {
    if (!el.paneAnalytics) return;

    // 1. Enter loading state
    el.analyticsLoadingState.style.display = 'block';
    el.analyticsErrorState.style.display = 'none';
    el.analyticsEmptyBanner.style.display = 'none';
    el.analyticsContent.style.display = 'none';

    try {
      const data = await API.getAnalyticsOverview();
      const funnel = data.funnel || {};

      // 2. Populate KPI Cards
      el.kpiTotalOpps.textContent = safeText(funnel.total_opportunities ?? data.total_opportunities, '0');
      el.kpiReviewed.textContent = safeText(funnel.opportunities_reviewed, '0');
      el.kpiReviewedRate.textContent = funnel.review_rate !== null ? `Review Rate: ${formatRate(funnel.review_rate)}` : '--';

      el.kpiApplications.textContent = safeText(funnel.applications_submitted, '0');
      el.kpiAppRate.textContent = funnel.application_rate !== null ? `App Rate: ${formatRate(funnel.application_rate)}` : '--';

      el.kpiResponses.textContent = safeText(funnel.responses_received, '0');
      el.kpiResponseRate.textContent = funnel.response_rate !== null ? `Resp Rate: ${formatRate(funnel.response_rate)}` : '--';

      el.kpiInterviews.textContent = safeText(funnel.interviews_held, '0');
      el.kpiInterviewRate.textContent = funnel.interview_rate !== null ? `Interview Rate: ${formatRate(funnel.interview_rate)}` : '--';

      el.kpiOffers.textContent = safeText(funnel.offers_received, '0');
      el.kpiOfferRate.textContent = funnel.offer_rate !== null ? `Offer Rate: ${formatRate(funnel.offer_rate)}` : '--';

      el.kpiWins.textContent = safeText(funnel.wins_secured, '0');
      el.kpiWinRate.textContent = funnel.win_rate !== null ? `Win Rate: ${formatRate(funnel.win_rate)}` : '--';

      // 3. Truthful Empty Telemetry Handling
      const hasTelemetry = Number(funnel.applications_submitted || 0) > 0;
      if (!hasTelemetry) {
        el.analyticsEmptyBanner.style.display = 'block';
      } else {
        el.analyticsEmptyBanner.style.display = 'none';
      }

      // 4. Render Funnel Steps Visualization
      el.funnelBars.innerHTML = '';
      const totalBaseline = Math.max(Number(funnel.total_opportunities || 0), 1);

      const funnelSteps = [
        { label: '1. Ingested & Evaluated', count: funnel.total_opportunities || 0, rate: null, color: '#38bdf8' },
        { label: '2. Reviewed by Operator', count: funnel.opportunities_reviewed || 0, rate: funnel.review_rate, color: '#818cf8' },
        { label: '3. Applications Submitted', count: funnel.applications_submitted || 0, rate: funnel.application_rate, color: '#a78bfa' },
        { label: '4. Recruiter Responses', count: funnel.responses_received || 0, rate: funnel.response_rate, color: '#f59e0b' },
        { label: '5. Interviews Conducted', count: funnel.interviews_held || 0, rate: funnel.interview_rate, color: '#ec4899' },
        { label: '6. Offers Extended', count: funnel.offers_received || 0, rate: funnel.offer_rate, color: '#06b6d4' },
        { label: '7. Offers Won / Hired', count: funnel.wins_secured || 0, rate: funnel.win_rate, color: '#10b981' }
      ];

      funnelSteps.forEach(step => {
        const stepEl = document.createElement('div');
        stepEl.className = 'funnel-step';

        const headerEl = document.createElement('div');
        headerEl.className = 'funnel-step-header';

        const labelSpan = document.createElement('span');
        labelSpan.textContent = step.label;

        const countSpan = document.createElement('span');
        countSpan.className = 'funnel-step-count';
        const rateSuffix = step.rate !== null ? ` (${formatRate(step.rate)})` : '';
        countSpan.textContent = `${step.count}${rateSuffix}`;

        headerEl.appendChild(labelSpan);
        headerEl.appendChild(countSpan);

        const barBg = document.createElement('div');
        barBg.className = 'funnel-bar-bg';

        const barFill = document.createElement('div');
        barFill.className = 'funnel-bar-fill';
        const fillWidth = (funnel.total_opportunities || 0) > 0
          ? Math.min(Math.max((step.count / totalBaseline) * 100, 0), 100)
          : 0;
        barFill.style.width = `${fillWidth}%`;
        barFill.style.backgroundColor = step.color;

        barBg.appendChild(barFill);
        stepEl.appendChild(headerEl);
        stepEl.appendChild(barBg);
        el.funnelBars.appendChild(stepEl);
      });

      // 5. Render Sources Table
      el.sourcesTableBody.innerHTML = '';
      const sources = data.sources || [];
      if (sources.length === 0) {
        const emptyRow = document.createElement('tr');
        const emptyCell = document.createElement('td');
        emptyCell.colSpan = 7;
        emptyCell.className = 'text-muted';
        emptyCell.textContent = 'No source breakdown records available.';
        emptyRow.appendChild(emptyCell);
        el.sourcesTableBody.appendChild(emptyRow);
      } else {
        sources.forEach(src => {
          const row = document.createElement('tr');

          const tdSrc = document.createElement('td');
          tdSrc.style.fontWeight = '600';
          tdSrc.textContent = src.dimension_value || 'unknown';

          const tdOpps = document.createElement('td');
          tdOpps.textContent = safeText(src.total_opportunities, '0');

          const tdApps = document.createElement('td');
          tdApps.textContent = safeText(src.applications, '0');

          const tdResp = document.createElement('td');
          tdResp.textContent = safeText(src.responses, '0');

          const tdInt = document.createElement('td');
          tdInt.textContent = safeText(src.interviews, '0');

          const tdWins = document.createElement('td');
          tdWins.textContent = safeText(src.wins, '0');

          const tdRate = document.createElement('td');
          tdRate.textContent = formatRate(src.response_rate);

          row.appendChild(tdSrc);
          row.appendChild(tdOpps);
          row.appendChild(tdApps);
          row.appendChild(tdResp);
          row.appendChild(tdInt);
          row.appendChild(tdWins);
          row.appendChild(tdRate);

          el.sourcesTableBody.appendChild(row);
        });
      }

      // 6. Render Score Bands Table
      el.scoreBandsTableBody.innerHTML = '';
      const bands = data.score_bands || [];
      if (bands.length === 0) {
        const emptyRow = document.createElement('tr');
        const emptyCell = document.createElement('td');
        emptyCell.colSpan = 7;
        emptyCell.className = 'text-muted';
        emptyCell.textContent = 'No score band records available.';
        emptyRow.appendChild(emptyCell);
        el.scoreBandsTableBody.appendChild(emptyRow);
      } else {
        bands.forEach(band => {
          const row = document.createElement('tr');

          const tdBand = document.createElement('td');
          tdBand.style.fontWeight = '600';
          tdBand.textContent = band.band_name || `${band.min_score}-${band.max_score}`;

          const tdOpps = document.createElement('td');
          tdOpps.textContent = safeText(band.total_opportunities, '0');

          const tdApps = document.createElement('td');
          tdApps.textContent = safeText(band.applications, '0');

          const tdResp = document.createElement('td');
          tdResp.textContent = safeText(band.responses, '0');

          const tdInt = document.createElement('td');
          tdInt.textContent = safeText(band.interviews, '0');

          const tdWins = document.createElement('td');
          tdWins.textContent = safeText(band.wins, '0');

          const tdRate = document.createElement('td');
          tdRate.textContent = formatRate(band.win_rate);

          row.appendChild(tdBand);
          row.appendChild(tdOpps);
          row.appendChild(tdApps);
          row.appendChild(tdResp);
          row.appendChild(tdInt);
          row.appendChild(tdWins);
          row.appendChild(tdRate);

          el.scoreBandsTableBody.appendChild(row);
        });
      }

      // 7. Render Empirical Signals List
      el.analyticsSignalsList.innerHTML = '';
      const signals = data.signals || [];
      if (signals.length === 0) {
        const p = document.createElement('p');
        p.className = 'text-muted';
        p.textContent = 'No empirical outcome signals recorded.';
        el.analyticsSignalsList.appendChild(p);
      } else {
        signals.forEach(sig => {
          const card = document.createElement('div');
          card.className = 'signal-card';

          const info = document.createElement('div');
          info.className = 'signal-info';

          const keySpan = document.createElement('span');
          keySpan.className = 'signal-key';
          keySpan.textContent = `[${(sig.signal_type || 'SIGNAL').toUpperCase()}] ${sig.dimension}:${sig.key}`;

          const descSpan = document.createElement('span');
          descSpan.className = 'signal-desc';
          descSpan.textContent = sig.description || '';

          info.appendChild(keySpan);
          info.appendChild(descSpan);

          const relSpan = document.createElement('span');
          relSpan.className = `badge ${(sig.reliability || 'insufficient').toLowerCase()}`;
          relSpan.textContent = (sig.reliability || 'ESTIMATED').toUpperCase();

          card.appendChild(info);
          card.appendChild(relSpan);
          el.analyticsSignalsList.appendChild(card);
        });
      }

      // 8. Reveal content
      el.analyticsContent.style.display = 'block';
    } catch (err) {
      el.analyticsErrorTitle.textContent = 'Failed to load analytics';
      el.analyticsErrorMessage.textContent = err.message || 'Error fetching telemetry data from API.';
      el.analyticsErrorState.style.display = 'block';
    } finally {
      el.analyticsLoadingState.style.display = 'none';
    }
  }

  // --- Decision Action Handlers ---
  function openDecisionModal(actionType, eventType, targetState) {
    if (!state.selectedOpportunity) {
      showToast('Please select an opportunity first.', 'error');
      return;
    }

    state.pendingAction = { actionType, eventType, targetState };
    el.dialogJobTitle.textContent = state.selectedOpportunity.job_title || 'Selected Position';
    el.dialogActionTag.className = `action-tag ${actionType.toLowerCase()}`;
    el.dialogActionTag.textContent = actionType;
    el.dialogTargetState.textContent = targetState;
    el.dialogReason.value = '';
    el.dialogNotes.value = '';

    if (typeof el.decisionDialog.showModal === 'function') {
      el.decisionDialog.showModal();
    } else {
      el.decisionDialog.setAttribute('open', '');
    }
  }

  function closeDecisionModal() {
    state.pendingAction = null;
    if (typeof el.decisionDialog.close === 'function') {
      el.decisionDialog.close();
    } else {
      el.decisionDialog.removeAttribute('open');
    }
  }

  async function executeDecision() {
    if (!state.pendingAction || !state.selectedOpportunity) return;
    const { actionType, eventType } = state.pendingAction;
    const oppId = state.selectedOpportunity.id;

    const payload = {
      event_type: eventType,
      reason: el.dialogReason.value.trim() || null,
      notes: el.dialogNotes.value.trim() || null,
      metadata: {
        verdict: actionType,
        reviewer: el.dialogReviewer.value.trim() || 'Operator',
        recorded_at: new Date().toISOString()
      }
    };

    closeDecisionModal();

    try {
      el.detailLoadingState.style.display = 'block';
      el.detailContent.style.display = 'none';

      await API.recordOutcomeEvent(oppId, payload);
      showToast(`Decision recorded: ${actionType}`, 'success');

      // Refresh opportunity and queue
      await selectOpportunity(oppId);
      await loadQueue();
    } catch (err) {
      showToast(err.message, 'error');
      el.detailLoadingState.style.display = 'none';
      el.detailContent.style.display = 'flex';
    }
  }

  // --- Application Submission Modal Handlers ---
  function openSubmissionModal() {
    if (!state.selectedOpportunity) {
      showToast('Please select an opportunity first.', 'error');
      return;
    }

    const opp = state.selectedOpportunity;
    el.subDialogJobTitle.textContent = `${opp.job_title || 'Position'} @ ${opp.company_name || 'Company'}`;
    el.subConfirmationRef.value = '';

    // Detect channel from source
    const sourceStr = (opp.source || '').toLowerCase();
    if (sourceStr.includes('greenhouse')) {
      el.subChannelSelect.value = 'greenhouse';
    } else if (sourceStr.includes('lever')) {
      el.subChannelSelect.value = 'lever';
    } else if (sourceStr.includes('ashby')) {
      el.subChannelSelect.value = 'ashby';
    } else {
      el.subChannelSelect.value = 'company_portal';
    }

    // Synthesize evidence-backed tailoring draft parameters
    let tailoredNotes = `Tailored application notes for ${opp.job_title || 'Role'} at ${opp.company_name || 'Company'}:\n`;
    tailoredNotes += `• Core Focus: SEO architecture, digital marketing strategy, automation.\n`;
    if (state.selectedDoc && state.selectedDoc.evidence && state.selectedDoc.evidence.length > 0) {
      const matchedSkills = state.selectedDoc.evidence
        .map(e => e.capability_name || e.extracted_value)
        .filter(Boolean)
        .slice(0, 5);
      if (matchedSkills.length > 0) {
        tailoredNotes += `• Key Matched Capabilities: ${matchedSkills.join(', ')}\n`;
      }
    }
    tailoredNotes += `• Supporting Technical Skills: Python automation, WordPress engineering, HTML/CSS scripting.`;
    el.subCustomNotes.value = tailoredNotes;

    if (typeof el.submissionDialog.showModal === 'function') {
      el.submissionDialog.showModal();
    } else {
      el.submissionDialog.setAttribute('open', '');
    }
  }

  function closeSubmissionModal() {
    if (typeof el.submissionDialog.close === 'function') {
      el.submissionDialog.close();
    } else {
      el.submissionDialog.removeAttribute('open');
    }
  }

  async function executeSubmission() {
    if (!state.selectedOpportunity) return;
    const oppId = state.selectedOpportunity.id;

    const payload = {
      submission_channel: el.subChannelSelect.value,
      confirmation_reference: el.subConfirmationRef.value.trim() || null,
      customized_notes: el.subCustomNotes.value.trim() || null,
      applicant: el.subApplicant.value.trim() || 'Operator'
    };

    closeSubmissionModal();

    try {
      el.detailLoadingState.style.display = 'block';
      el.detailContent.style.display = 'none';

      const result = await API.submitApplication(oppId, payload);
      showToast(`Application recorded: Submitted via ${result.submission_channel}`, 'success');

      // Refresh opportunity and queue
      await selectOpportunity(oppId);
      await loadQueue();
    } catch (err) {
      showToast(err.message, 'error');
      el.detailLoadingState.style.display = 'none';
      el.detailContent.style.display = 'flex';
    }
  }

  // --- Post-Application Modal Handlers (Phase 3D) ---
  function openPostAppModal(actionType, eventType, targetState, opts = {}) {
    if (!state.selectedOpportunity) {
      showToast('Please select an opportunity first.', 'error');
      return;
    }

    const opp = state.selectedOpportunity;
    state.pendingPostApp = { actionType, eventType, targetState };

    el.postAppJobTitle.textContent = `${opp.job_title || 'Position'} @ ${opp.company_name || 'Company'}`;
    el.postAppActionTag.className = `action-tag ${eventType}`;
    el.postAppActionTag.textContent = actionType;
    el.postAppTargetState.textContent = targetState;
    el.postAppReason.value = opts.defaultReason || '';
    el.postAppNotes.value = '';
    el.postAppContactName.value = '';
    el.postAppCompensation.value = '';

    el.groupInterviewStage.style.display = eventType === 'interview' ? 'flex' : 'none';
    el.groupCompensation.style.display = (eventType === 'offer' || eventType === 'won') ? 'flex' : 'none';
    el.groupContactName.style.display = (eventType === 'response_received' || eventType === 'interview' || eventType === 'offer') ? 'flex' : 'none';

    if (typeof el.postAppDialog.showModal === 'function') {
      el.postAppDialog.showModal();
    } else {
      el.postAppDialog.setAttribute('open', '');
    }
  }

  function closePostAppModal() {
    state.pendingPostApp = null;
    if (typeof el.postAppDialog.close === 'function') {
      el.postAppDialog.close();
    } else {
      el.postAppDialog.removeAttribute('open');
    }
  }

  async function executePostAppEvent() {
    if (!state.pendingPostApp || !state.selectedOpportunity) return;
    const { actionType, eventType } = state.pendingPostApp;
    const oppId = state.selectedOpportunity.id;

    const payload = {
      event_type: eventType,
      reason: el.postAppReason.value.trim() || null,
      notes: el.postAppNotes.value.trim() || null,
      earned_compensation: el.postAppCompensation.value ? Number(el.postAppCompensation.value) : null,
      metadata: {
        recorded_by: el.postAppReviewer.value.trim() || 'Operator',
        contact_name: el.postAppContactName.value.trim() || null,
        interview_stage: eventType === 'interview' ? el.postAppInterviewStage.value : null,
        recorded_at: new Date().toISOString()
      }
    };

    closePostAppModal();

    try {
      el.detailLoadingState.style.display = 'block';
      el.detailContent.style.display = 'none';

      await API.recordOutcomeEvent(oppId, payload);
      showToast(`Lifecycle event recorded: ${actionType}`, 'success');

      await selectOpportunity(oppId);
      await loadQueue();
    } catch (err) {
      showToast(err.message, 'error');
      el.detailLoadingState.style.display = 'none';
      el.detailContent.style.display = 'flex';
    }
  }

  // --- Event Listeners Setup ---
  function setupEventListeners() {
    // Refresh & Health
    el.btnRefreshQueue.addEventListener('click', () => loadQueue());

    // Mode Switcher (Phase 6B)
    if (el.tabModeQueue) {
      el.tabModeQueue.addEventListener('click', () => setViewMode('queue'));
    }
    if (el.tabModeAll) {
      el.tabModeAll.addEventListener('click', () => setViewMode('all'));
    }

    // All Jobs Search (300ms debounce)
    if (el.allJobsSearchInput) {
      el.allJobsSearchInput.addEventListener('input', (e) => {
        const val = e.target.value.trim();
        state.allJobsFilters.q = val;
        if (el.btnAllJobsClearSearch) {
          el.btnAllJobsClearSearch.style.display = val ? 'block' : 'none';
        }
        clearTimeout(state.searchDebounceTimer);
        state.searchDebounceTimer = setTimeout(() => {
          loadAllJobs(1);
        }, 300);
      });
    }

    if (el.btnAllJobsClearSearch) {
      el.btnAllJobsClearSearch.addEventListener('click', () => {
        if (el.allJobsSearchInput) el.allJobsSearchInput.value = '';
        state.allJobsFilters.q = '';
        el.btnAllJobsClearSearch.style.display = 'none';
        loadAllJobs(1);
      });
    }

    // All Jobs Filters (Phase 6B)
    if (el.allJobsFilterStageA) {
      el.allJobsFilterStageA.addEventListener('change', (e) => {
        state.allJobsFilters.stage_a = e.target.value;
        loadAllJobs(1);
      });
    }
    if (el.allJobsFilterStageB) {
      el.allJobsFilterStageB.addEventListener('change', (e) => {
        state.allJobsFilters.stage_b = e.target.value;
        loadAllJobs(1);
      });
    }
    if (el.allJobsFilterHumanReview) {
      el.allJobsFilterHumanReview.addEventListener('change', (e) => {
        state.allJobsFilters.human_review = e.target.value;
        loadAllJobs(1);
      });
    }
    if (el.allJobsSort) {
      el.allJobsSort.addEventListener('change', (e) => {
        state.allJobsFilters.sort = e.target.value;
        loadAllJobs(1);
      });
    }

    // All Jobs Pagination (Phase 6B)
    if (el.allJobsPageSize) {
      el.allJobsPageSize.addEventListener('change', (e) => {
        state.allJobsPageSize = parseInt(e.target.value, 10) || 25;
        loadAllJobs(1);
      });
    }
    if (el.btnAllJobsPrev) {
      el.btnAllJobsPrev.addEventListener('click', () => {
        if (state.allJobsPage > 1) {
          loadAllJobs(state.allJobsPage - 1);
        }
      });
    }
    if (el.btnAllJobsNext) {
      el.btnAllJobsNext.addEventListener('click', () => {
        if (state.allJobsPage < state.allJobsTotalPages) {
          loadAllJobs(state.allJobsPage + 1);
        }
      });
    }

    // Search Input
    el.searchInput.addEventListener('input', (e) => {
      state.filters.search = e.target.value;
      el.btnClearSearch.style.display = e.target.value ? 'block' : 'none';
      applyFilters();
    });

    el.btnClearSearch.addEventListener('click', () => {
      el.searchInput.value = '';
      state.filters.search = '';
      el.btnClearSearch.style.display = 'none';
      applyFilters();
    });

    // Filters
    el.filterState.addEventListener('change', (e) => {
      state.filters.state = e.target.value;
      loadQueue();
    });

    el.filterPriority.addEventListener('change', (e) => {
      state.filters.priority = e.target.value;
      applyFilters();
    });

    el.filterRecommendation.addEventListener('change', (e) => {
      state.filters.recommendation = e.target.value;
      applyFilters();
    });

    // Operator Decision Controls
    if (el.btnSelectYes) {
      el.btnSelectYes.addEventListener('click', () => setDecision('yes'));
    }
    if (el.btnSelectMaybe) {
      el.btnSelectMaybe.addEventListener('click', () => setDecision('maybe'));
    }
    if (el.btnSelectNo) {
      el.btnSelectNo.addEventListener('click', () => setDecision('no'));
    }
    if (el.btnSubmitDecision) {
      el.btnSubmitDecision.addEventListener('click', () => executeHumanDecision());
    }

    // Action Buttons
    el.btnActionApprove.addEventListener('click', () => {
      openDecisionModal('APPROVE', 'reviewed', 'REVIEWED / ACCEPTED');
    });

    el.btnActionReject.addEventListener('click', () => {
      openDecisionModal('REJECT', 'rejected', 'REJECTED / REJECTED');
    });

    el.btnActionHold.addEventListener('click', () => {
      openDecisionModal('HOLD', 'reviewed', 'QUEUED / DEFERRED');
    });

    el.btnActionDraftSubmit.addEventListener('click', () => {
      openSubmissionModal();
    });

    // Post-Application Action Buttons (Phase 3D)
    el.btnActionResponse.addEventListener('click', () => {
      openPostAppModal('RECRUITER RESPONSE', 'response_received', 'RESPONSE RECEIVED', {
        defaultReason: 'Recruiter responded to application'
      });
    });

    el.btnActionInterview.addEventListener('click', () => {
      openPostAppModal('INTERVIEW', 'interview', 'INTERVIEW STAGE', {
        defaultReason: 'Interview round scheduled / completed'
      });
    });

    el.btnActionOffer.addEventListener('click', () => {
      openPostAppModal('OFFER', 'offer', 'OFFER EXTENDED', {
        defaultReason: 'Formal offer received'
      });
    });

    el.btnActionWon.addEventListener('click', () => {
      openPostAppModal('WON / HIRED', 'won', 'WON / ACCEPTED', {
        defaultReason: 'Offer accepted; candidate hired'
      });
    });

    el.btnActionPostReject.addEventListener('click', () => {
      openPostAppModal('REJECTION', 'rejected', 'REJECTED / CLOSED', {
        defaultReason: 'Application or interview rejected by employer'
      });
    });

    el.btnActionWithdraw.addEventListener('click', () => {
      openPostAppModal('WITHDRAW', 'withdrawn', 'WITHDRAWN / CLOSED', {
        defaultReason: 'Candidate withdrew application'
      });
    });

    // Decision Dialog Buttons
    el.btnDialogConfirm.addEventListener('click', executeDecision);
    el.btnDialogCancel.addEventListener('click', closeDecisionModal);
    el.btnDialogClose.addEventListener('click', closeDecisionModal);

    // Submission Dialog Buttons
    if (el.btnTailorAI) {
      el.btnTailorAI.addEventListener('click', async () => {
        if (!state.selectedOpportunity) return;
        const oppId = state.selectedOpportunity.id;

        try {
          if (el.tailorLoading) el.tailorLoading.style.display = 'block';
          el.btnTailorAI.disabled = true;

          const artifact = await API.tailorOpportunity(oppId);

          let formatted = `=== TAILORED RESUME BULLETS ===
`;
          (artifact.tailored_bullets || []).forEach(b => {
            formatted += `? [${b.capability_name}] ${b.text}
  (Matches: ${b.evidence_value})
`;
          });

          if (artifact.cover_letter && artifact.cover_letter.full_text) {
            formatted += `
=== TAILORED COVER LETTER ===
${artifact.cover_letter.full_text}
`;
          }

          if (artifact.provenance_citations && artifact.provenance_citations.length > 0) {
            formatted += `
=== CITATIONS & PROVENANCE ===
` + artifact.provenance_citations.map(c => `• ${c}`).join('\n') + '\n';
          }

          el.subCustomNotes.value = formatted.trim();
          showToast('? Tailored application draft generated with AI!', 'success');
        } catch (err) {
          showToast(err.message, 'error');
        } finally {
          if (el.tailorLoading) el.tailorLoading.style.display = 'none';
          el.btnTailorAI.disabled = false;
        }
      });
    }

    el.btnSubDialogConfirm.addEventListener('click', executeSubmission);
    el.btnSubDialogCancel.addEventListener('click', closeSubmissionModal);
    el.btnSubDialogClose.addEventListener('click', closeSubmissionModal);

    // Post-App Dialog Buttons
    el.btnPostAppConfirm.addEventListener('click', executePostAppEvent);
    el.btnPostAppCancel.addEventListener('click', closePostAppModal);
    el.btnPostAppClose.addEventListener('click', closePostAppModal);

    // Pipeline Analytics Refresh
    if (el.btnRefreshAnalytics) {
      el.btnRefreshAnalytics.addEventListener('click', () => renderAnalyticsTab());
    }

    // Tab Switching
    el.tabBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        const tab = btn.dataset.tab;
        state.currentTab = tab;

        el.tabBtns.forEach(b => b.classList.remove('active'));
        el.tabPanes.forEach(p => p.classList.remove('active'));

        btn.classList.add('active');
        const targetPane = document.getElementById(`pane${tab.charAt(0).toUpperCase() + tab.slice(1)}`);
        if (targetPane) targetPane.classList.add('active');

        if (tab === 'analytics') {
          renderAnalyticsTab();
        }
        if (tab === 'tailoring') {
          renderTailoringTab();
        }
      });
    });
  }

  // --- App Initialization ---
  async function init() {
    setupEventListeners();
    await updateHealthStatus();

    // Hydrate live All Jobs universe count on startup (lightweight read, non-blocking)
    API.getAllOpportunities({ page: 1, page_size: 1 })
      .then(res => {
        if (res && res.total !== undefined) {
          state.allJobsTotal = res.total;
          if (el.allJobsUniverseCount) {
            el.allJobsUniverseCount.textContent = res.total;
          }
        }
      })
      .catch(() => {
        // Graceful fallback: maintain neutral '--' placeholder without throwing or blocking
      });

    await loadQueue();
  }

  document.addEventListener('DOMContentLoaded', init);
})();
