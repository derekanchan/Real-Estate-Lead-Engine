from __future__ import annotations

import re

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.raw_document import RawDocument


class JobEvidenceExtractor:
    """
    Deterministic first-pass extractor for job postings.

    This version deliberately uses rules rather than an LLM.
    Gemini will replace/extend these rules later.
    """

    def extract(self, document: RawDocument) -> list[Evidence]:
        evidence: list[Evidence] = []

        evidence.extend(self._extract_job_title(document))
        evidence.extend(self._extract_technologies(document))
        evidence.extend(self._extract_marketing_capabilities(document))
        evidence.extend(self._extract_real_estate_signals(document))
        evidence.extend(self._extract_locations(document))
        evidence.extend(self._extract_experience(document))
        evidence.extend(self._extract_compensation_terms(document))
        evidence.extend(self._extract_remote_policy(document))

        return evidence

    @staticmethod
    def _segment_job_content(raw_content: str) -> tuple[str, str]:
        """
        Segment raw job content into (job_specific_content, boilerplate_content).

        Job-specific content includes:
        - Job Title
        - Responsibilities / Duties
        - Requirements / Qualifications / Desired Skills
        - Role Overview / Summary

        Boilerplate content includes:
        - Company 'About Us' / Overview
        - Agency / Recruiter descriptions (e.g. Lemon.io)
        - Generic technology inventory / services lists
        - EEO / Legal / Privacy footers
        """
        boilerplate_header_patterns = [
            r"^\s*#*\s*(?:about\s+(?:us|the\s+company|lemon\.io|our\s+client|our\s+agency|the\s+team|[a-z0-9_.-]+))\b",
            r"^\s*#*\s*(?:who\s+we\s+are|company\s+overview|company\s+description|about\s+the\s+employer)\b",
            r"^\s*#*\s*(?:equal\s+opportunity\s+employer|eeo(?:c)?\s+statement|diversity(?:,\s*equity)?\s*(?:&|and)\s*inclusion)\b",
            r"^\s*#*\s*(?:privacy\s+policy|legal\s+notice|all\s+qualified\s+applicants)\b",
            r"^\s*#*\s*(?:our\s+(?:specialists|developers|engineers|consultants|team|network)\s+work\s+with)\b",
            r"^\s*#*\s*(?:technologies\s+(?:we|our\s+clients)\s+work\s+with)\b",
            r"^\s*#*\s*(?:join\s+our\s+talent\s+network|why\s+join\s+us)\b",
            r"^\s*#*\s*(?:compensation\s+(?:overview|structure|philosophy|strategy|bands?|ranges?)|salary\s+(?:bands?|ranges?|structure|information)|total\s+rewards|pay\s+(?:and\s+benefits|transparency|ranges?)|benefits\s+(?:overview|and\s+perks)?)\b",
        ]

        job_specific_header_patterns = [
            r"^\s*#*\s*(?:job\s+title|position|role|title)\s*:",
            r"^\s*#*\s*(?:responsibilities|what\s+you(?:'ll|\s+will)\s+do|duties|core\s+responsibilities|key\s+responsibilities)\b",
            r"^\s*#*\s*(?:requirements|qualifications|what\s+we(?:'re|\s+are)\s+looking\s+for|what\s+you\s+bring|skills|desired\s+skills)\b",
            r"^\s*#*\s*(?:about\s+the\s+role|role\s+overview|job\s+summary|the\s+opportunity)\b",
        ]

        incidental_boilerplate_patterns = [
            r"\b(?:our\s+(?:specialists|developers|engineers|consultants|freelancers|network)\s+work\s+with)\b",
            r"\b(?:about\s+lemon\.io|lemon\.io\s+is\s+a\s+marketplace)\b",
            r"\b(?:equal\s+opportunity\s+employer|all\s+qualified\s+applicants\s+will\s+receive\s+consideration)\b",
            r"\b(?:geo\s+ranges|geographic\s+pay(?:\s+differentials?)?|global\s+compensation\s+strategy|salary\s+bands\s+seem\s+quite\s+wide)\b",
            r"\b(?:is\s+a\s+leading\s+.*?platform|founded\s+in\s+\d{4}\s+and\s+headquartered\s+in|support\s+over\s+\d+.*?businesses)\b",
        ]

        job_lines: list[str] = []
        boilerplate_lines: list[str] = []
        in_job_specific = True

        for line in raw_content.splitlines():
            line_stripped = line.strip()
            if not line_stripped:
                if in_job_specific:
                    job_lines.append(line)
                else:
                    boilerplate_lines.append(line)
                continue

            # Check for header transitions
            is_bp_header = any(re.search(pat, line_stripped, re.IGNORECASE) for pat in boilerplate_header_patterns)
            is_job_header = any(re.search(pat, line_stripped, re.IGNORECASE) for pat in job_specific_header_patterns)

            if is_bp_header:
                in_job_specific = False
            elif is_job_header:
                in_job_specific = True

            # Even if in job-specific, check for incidental isolated boilerplate statements
            is_incidental_bp = any(re.search(pat, line_stripped, re.IGNORECASE) for pat in incidental_boilerplate_patterns)

            if in_job_specific and not is_incidental_bp:
                job_lines.append(line)
            else:
                boilerplate_lines.append(line)

        job_specific_text = "\n".join(job_lines)
        boilerplate_text = "\n".join(boilerplate_lines)
        return job_specific_text, boilerplate_text

    def _extract_job_title(
        self,
        document: RawDocument,
    ) -> list[Evidence]:

        lines = [
            line.strip()
            for line in document.raw_content.splitlines()
            if line.strip()
        ]

        if not lines:
            return []

        title_patterns = (
            r"^(?:job\s+title|position|role|title)\s*:\s*(.+)$",
        )

        for line in lines[:5]:
            for pattern in title_patterns:
                match = re.match(
                    pattern,
                    line,
                    flags=re.IGNORECASE,
                )

                if match:
                    title = match.group(1).strip()

                    return [
                        Evidence(
                            category=EvidenceCategory.JOB_TITLE,
                            value=title,
                            supporting_text=line,
                            source_document_id=document.id,
                            extracted_by="JobEvidenceExtractor",
                        )
                    ]

        # Fallback: Real-estate / advisory headline before em-dash, en-dash, or pipe
        first_line = lines[0]
        headline_match = re.match(
            r"^([A-Z][A-Za-z0-9/&,\- ]{2,70}?\b(?:Broker|Property Advisor|Real Estate Advisor|Advisor|Leasing Director|Acquisitions?(?:\s+(?:Manager|Director))?|Real Estate Consultant|Brokerage Director))\s*(?:[—–|]|\s-\s)",
            first_line,
        )
        if headline_match:
            clean_title = headline_match.group(1).strip()
            return [
                Evidence(
                    category=EvidenceCategory.JOB_TITLE,
                    value=clean_title,
                    supporting_text=first_line,
                    source_document_id=document.id,
                    extracted_by="JobEvidenceExtractor",
                )
            ]

        # Fallback: Recover title from WWR URL slug if present
        if document.source_url and "weworkremotely.com/remote-jobs/" in document.source_url:
            slug = document.source_url.split("weworkremotely.com/remote-jobs/")[-1].split("?")[0].strip("/")
            if "-" in slug:
                _, title_part = slug.split("-", 1)
                clean_title = title_part.replace("-", " ").strip().title()
                if clean_title:
                    return [
                        Evidence(
                            category=EvidenceCategory.JOB_TITLE,
                            value=clean_title,
                            supporting_text=f"Extracted from source URL slug: {slug}",
                            source_document_id=document.id,
                            extracted_by="JobEvidenceExtractor",
                        )
                    ]

        return []

    def _extract_technologies(
        self,
        document: RawDocument,
    ) -> list[Evidence]:

        technology_names = (
            "Python",
            "FastAPI",
            "n8n",
            "Next.js",
            "Supabase",
            "Docker",
            "Playwright",
            "HTML",
            "CSS",
            "JavaScript",
            "WordPress",
        )

        job_specific_content, _ = self._segment_job_content(document.raw_content)
        lines = [line.strip() for line in job_specific_content.splitlines() if line.strip()]
        evidence: list[Evidence] = []

        for technology in technology_names:
            pat = rf"\b{re.escape(technology)}\b"

            # Prefer body lines for richer responsibility/requirement supporting text
            matched_line = None
            for line in lines:
                if not re.match(r"^(?:job\s+title|position|role|title)\s*:", line, re.IGNORECASE):
                    if not self._is_company_overview_line(line) and re.search(pat, line, re.IGNORECASE):
                        matched_line = line
                        break

            if not matched_line:
                for match in re.finditer(pat, job_specific_content, flags=re.IGNORECASE):
                    candidate_line = self._find_supporting_line(
                        job_specific_content,
                        match.start(),
                    )
                    if candidate_line and not self._is_company_overview_line(candidate_line):
                        matched_line = candidate_line
                        break

            if matched_line:
                evidence.append(
                    Evidence(
                        category=EvidenceCategory.TECHNOLOGY,
                        value=technology,
                        supporting_text=matched_line,
                        source_document_id=document.id,
                        extracted_by="JobEvidenceExtractor",
                    )
                )

        return evidence

    @staticmethod
    def _is_company_overview_line(line: str) -> bool:
        clean = line.strip().lower()
        return bool(
            re.search(
                r"\b(?:is\s+a\s+leading|is\s+an?\s+ai-powered|our\s+solutions,?\s+including|founded\s+in\s+\d{4}|headquartered\s+in|we\s+are\s+a\s+leading|we\s+use\s+geo\s+ranges|geographic\s+pay\s+differentials)\b",
                clean,
            )
        )

    def _extract_marketing_capabilities(
        self,
        document: RawDocument,
    ) -> list[Evidence]:
        """
        Extract deterministic evidence for digital marketing, SEO, AI marketing,
        marketing automation, content strategy, and copywriting.
        Only extracts from job-specific content, ignoring boilerplate and legal footers.
        """
        capability_patterns: list[tuple[str, str]] = [
            ("Digital Marketing", r"\b(?:digital\s+marketing|performance\s+marketing|growth\s+marketing|online\s+marketing|digital\s+strategy)\b"),
            ("SEO", r"\b(?:seo|search\s+engine\s+optimization|technical\s+seo|on-page\s+seo|search\s+strategy|organic\s+search|(?:geo\s+(?:optimization|strategy|search|ranking))|generative\s+engine\s+optimization|generative\s+search\s+optimization|ai\s+search\s+optimization|aeo|answer\s+engine\s+optimization)\b"),
            ("AI Marketing", r"\b(?:ai\s+marketing|generative\s+ai\s+marketing|ai\s+content|marketing\s+ai)\b"),
            ("Marketing Automation", r"\b(?:marketing\s+automation|workflow\s+automation|ai\s+workflows|automation\s+workflows|crm\s+automation|lead\s+automation|campaign\s+automation|martech|marketing\s+technology|martech\s+automation)\b"),
            ("WordPress", r"\b(?:wordpress|cms|wordpress\s+management|wordpress\s+seo|wordpress\s+content)\b"),
            ("Content Strategy", r"\b(?:content\s+strategy|content\s+marketing|editorial\s+strategy|content\s+operations)\b"),
            ("Copywriting", r"\b(?:copywriting|conversion\s+copy|website\s+copy|landing\s+page\s+copy|ad\s+copy)\b"),
            ("AI-Assisted Marketing Operations", r"\b(?:marketing\s+operations|marketing\s+ops|ai\s+operations|ai-assisted\s+marketing\s+operations)\b"),
        ]

        job_specific_content, _ = self._segment_job_content(document.raw_content)
        lines = [line.strip() for line in job_specific_content.splitlines() if line.strip()]
        evidence: list[Evidence] = []
        seen_caps: set[str] = set()

        for cap_name, pattern in capability_patterns:
            if cap_name in seen_caps:
                continue

            # Prefer body lines for richer responsibility/requirement supporting text
            matched_line = None
            for line in lines:
                if not re.match(r"^(?:job\s+title|position|role|title)\s*:", line, re.IGNORECASE):
                    if not self._is_company_overview_line(line) and re.search(pattern, line, re.IGNORECASE):
                        matched_line = line
                        break

            if not matched_line:
                for match in re.finditer(pattern, job_specific_content, flags=re.IGNORECASE):
                    candidate_line = self._find_supporting_line(
                        job_specific_content,
                        match.start(),
                    )
                    if candidate_line and not self._is_company_overview_line(candidate_line):
                        matched_line = candidate_line
                        break

            if matched_line:
                seen_caps.add(cap_name)
                evidence.append(
                    Evidence(
                        category=EvidenceCategory.SKILL,
                        value=cap_name,
                        supporting_text=matched_line,
                        source_document_id=document.id,
                        extracted_by="JobEvidenceExtractor",
                    )
                )

        return evidence

    def _extract_pattern_evidence(
        self,
        document: RawDocument,
        patterns: list[tuple[str, str]],
        category: EvidenceCategory,
        *,
        case_sensitive: bool = False,
    ) -> list[Evidence]:
        """Extract deduplicated Evidence records for named regex patterns from lead-specific content."""
        job_specific_content, _ = self._segment_job_content(document.raw_content)
        lines = [line.strip() for line in job_specific_content.splitlines() if line.strip()]
        flags = 0 if case_sensitive else re.IGNORECASE
        evidence: list[Evidence] = []
        seen_values: set[str] = set()

        for label, pattern in patterns:
            if label in seen_values:
                continue

            matched_line = None
            for line in lines:
                if not re.match(r"^(?:job\s+title|position|role|title)\s*:", line, re.IGNORECASE):
                    if not self._is_company_overview_line(line) and re.search(pattern, line, flags):
                        matched_line = line
                        break

            if not matched_line:
                for match in re.finditer(pattern, job_specific_content, flags=flags):
                    candidate_line = self._find_supporting_line(job_specific_content, match.start())
                    if candidate_line and not self._is_company_overview_line(candidate_line):
                        matched_line = candidate_line
                        break

            if matched_line:
                seen_values.add(label)
                evidence.append(
                    Evidence(
                        category=category,
                        value=label,
                        supporting_text=matched_line,
                        source_document_id=document.id,
                        extracted_by="JobEvidenceExtractor",
                    )
                )

        return evidence

    def _extract_real_estate_signals(
        self,
        document: RawDocument,
    ) -> list[Evidence]:
        """Extract property/asset types, regulatory/compliance terms, and deal/transaction skills."""
        signal_patterns: list[tuple[str, str]] = [
            # Property / asset types & sourcing signals
            ("Commercial Real Estate", r"\bcommercial\s+real\s+estate\b"),
            ("Residential", r"\bresidential\b"),
            ("Mixed-Use", r"\bmixed[\s-]+use\b"),
            ("Development Plots", r"\bdevelopment\s+plots?\b|\bplotted\s+development\b"),
            ("Off-Market", r"\boff[\s-]+market\b"),
            ("Multifamily", r"\bmultifamily\b|\bmulti[\s-]+family\b"),
            ("Grade A Office", r"\bgrade[\s-]+a\s+office\b|\boffice\s+it\s+park\b"),
            ("Warehouse / Logistics", r"\bwarehouse(?:\s*/\s*|\s+and\s+|\s+)logistics\b"),
            ("Ready to Move", r"\bready[\s-]+to[\s-]+move\b"),
            ("Under Construction", r"\bunder[\s-]+construction\b"),
            ("Carpet Area", r"\bcarpet\s+area\b"),
            ("Cap Rate", r"\bcap\s+rate\b"),
            ("NOI", r"\bnoi\b|\bnet\s+operating\s+income\b"),
            ("Zoning", r"\b(?:zoning|rezoning)\b"),
            ("Building Permit", r"\bbuilding\s+permits?\b|\bpermit\s+valuation\b"),
            # Regulatory / compliance terms
            ("MahaRERA", r"\bmaharera\b"),
            ("K-RERA", r"\bk[\s-]?rera\b"),
            ("UP-RERA", r"\bup[\s-]?rera\b"),
            ("HRERA", r"\bhrera\b"),
            ("TS-RERA", r"\bts[\s-]?rera\b"),
            ("RERA", r"\brera(?:\s+(?:compliance|registered|registration))?\b"),
            ("Occupancy Certificate", r"\boccupancy\s+certificate\b"),
            ("Commencement Certificate", r"\bcommencement\s+certificate\b"),
            # Deal & transaction terms
            ("LOI", r"\bloi\b|\bletter\s+of\s+intent\b"),
            (
                "Registration",
                r"\b(?:from\s+loi\s+to\s+registration|property\s+registration|rera\s+registration|deed\s+registration|agreement\s+registration)\b",
            ),
            ("Deal Structuring", r"\bdeal\s+structuring\b"),
            ("Developer Relationships", r"\bdeveloper\s+relationships?\b"),
            ("CRM Pipeline Tracking", r"\bcrm\s+pipeline(?:\s+tracking)?\b"),
            ("Commercial Lease", r"\bcommercial\s+lease\b"),
            ("Tenant Improvement", r"\btenant\s+improvement\b"),
            ("Escrow", r"\bescrow\b"),
            ("Acquisition", r"\bacquisitions?\b"),
            ("Brokerage Hiring", r"\bbrokerage\s+hiring\b"),
            ("Triple Net", r"\btriple[\s-]+net\b|\bnnn\b"),
            ("Industrial Real Estate", r"\bindustrial\b"),
        ]
        return self._extract_pattern_evidence(document, signal_patterns, EvidenceCategory.SKILL)

    def _extract_locations(
        self,
        document: RawDocument,
    ) -> list[Evidence]:
        """Extract US and India real estate markets, corridors, cities, and micro-markets."""
        location_patterns: list[tuple[str, str]] = [
            # Multi-word corridors & micro-markets first
            ("Mumbai / Thane Corridor", r"\bmumbai\s*/\s*thane\s+corridor\b"),
            ("Mira Road East", r"\bmira\s+road\s*(?:\(e\)|\be\.?|\beast)\b"),
            ("Kanakia Road", r"\bkanakia(?:\s+road)?\b"),
            ("Beverly Park", r"\bbeverly\s+park\b"),
            ("Shanti Park", r"\bshanti\s+park\b"),
            ("Hatkesh", r"\bhatkesh(?:\s+(?:udhyog|udyog)\s+nagar|\s+nagar)?\b"),
            ("Mira Road West", r"\bmira\s+road\s*(?:\(w\)|\bw\.?|\bwest)\b"),
            ("Ghodbunder Road", r"\bghodbunder\s+road\b"),
            ("Thane West", r"\bthane\s+west\b"),
            ("Thane East", r"\bthane\s+east\b"),
            ("Outer Ring Road", r"\bouter\s+ring\s+road\b"),
            ("Lower Parel", r"\blower\s+parel\b"),
            ("Golf Course Extension", r"\bgolf\s+course\s+extension\b"),
            ("HITEC City", r"\bhitec\s+city\b"),
            ("Cyber City", r"\bcyber\s+city\b"),
            ("Sector 62", r"\bsector\s+62\b"),
            # Core cities & micro-markets (India & US profiles)
            ("Mumbai", r"\bmumbai\b"),
            ("Thane", r"\bthane\b"),
            ("BKC", r"\bbkc\b"),
            ("Bengaluru", r"\bbengaluru\b|\bbangalore\b"),
            ("Whitefield", r"\bwhitefield\b"),
            ("Sarjapur", r"\bsarjapur\b"),
            ("Pune", r"\bpune\b"),
            ("Hinjewadi", r"\bhinjewadi\b"),
            ("Baner", r"\bbaner\b"),
            ("Hyderabad", r"\bhyderabad\b"),
            ("Gachibowli", r"\bgachibowli\b"),
            ("Gurugram", r"\bgurugram\b|\bgurgaon\b"),
            ("Noida", r"\bnoida\b"),
            ("Chennai", r"\bchennai\b"),
            ("Ahmedabad", r"\bahmedabad\b"),
            ("Austin", r"\baustin\b"),
            ("Miami", r"\bmiami\b"),
            ("Phoenix", r"\bphoenix\b"),
            ("Charlotte", r"\bcharlotte\b"),
            ("Denver", r"\bdenver\b"),
            ("Dallas", r"\bdallas\b"),
            ("Atlanta", r"\batlanta\b"),
            ("Nashville", r"\bnashville\b"),
            ("Tampa", r"\btampa\b"),
            ("Dallas-Fort Worth", r"\bdallas[\s-]+fort\s+worth\b"),
            ("Downtown Austin", r"\bdowntown\s+austin\b"),
            ("Brickell", r"\bbrickell\b"),
            ("Houston", r"\bhouston\b"),
            ("Chicago", r"\bchicago\b"),
            ("New York", r"\bnew\s+york\b"),
        ]
        return self._extract_pattern_evidence(document, location_patterns, EvidenceCategory.LOCATION)

    def _extract_experience(
        self,
        document: RawDocument,
    ) -> list[Evidence]:
        """Extract numeric experience requirements such as '5+ years'."""
        job_specific_content, _ = self._segment_job_content(document.raw_content)
        evidence: list[Evidence] = []
        seen: set[str] = set()

        for match in re.finditer(
            r"\b(\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?))\b",
            job_specific_content,
            flags=re.IGNORECASE,
        ):
            normalized = re.sub(r"\s+", " ", match.group(1)).strip()
            key = normalized.lower()
            if key in seen:
                continue
            supporting_line = self._find_supporting_line(job_specific_content, match.start())
            if not supporting_line or self._is_company_overview_line(supporting_line):
                continue
            seen.add(key)
            evidence.append(
                Evidence(
                    category=EvidenceCategory.EXPERIENCE,
                    value=normalized,
                    supporting_text=supporting_line,
                    source_document_id=document.id,
                    extracted_by="JobEvidenceExtractor",
                )
            )

        return evidence

    def _extract_compensation_terms(
        self,
        document: RawDocument,
    ) -> list[Evidence]:
        """Extract real-estate commercial compensation terms (retainer, brokerage %, commission)."""
        job_specific_content, _ = self._segment_job_content(document.raw_content)
        evidence: list[Evidence] = []
        seen: set[str] = set()

        comp_patterns = (
            r"\bretainer\s+(?:plus|\+|and)\s+\d+(?:\.\d+)?%\s*(?:brokerage|commission|fee)(?:\s+on\s+[a-z0-9\s]+)?",
            r"\b\d+(?:\.\d+)?%\s*(?:brokerage|commission|fee)(?:\s+on\s+[a-z0-9\s]+)?",
            r"\bretainer\b",
            r"\b(?:inr|rs\.?|₹)\s*[\d,.]+\s*(?:lakhs?|crores?|lpa)\b",
        )

        for pat in comp_patterns:
            for match in re.finditer(pat, job_specific_content, flags=re.IGNORECASE):
                val = re.sub(r"\s+", " ", match.group(0)).strip(" .,:;")
                val_lower = val.lower()
                # Avoid overlapping subset matches when a fuller clause already matched (e.g. retainer + 2% brokerage)
                if any(val_lower in existing or existing in val_lower for existing in seen):
                    continue
                supporting_line = self._find_supporting_line(job_specific_content, match.start())
                if not supporting_line or self._is_company_overview_line(supporting_line):
                    continue
                seen.add(val_lower)
                evidence.append(
                    Evidence(
                        category=EvidenceCategory.SALARY,
                        value=val,
                        supporting_text=supporting_line,
                        source_document_id=document.id,
                        extracted_by="JobEvidenceExtractor",
                    )
                )

        return evidence

    def _extract_remote_policy(
        self,
        document: RawDocument,
    ) -> list[Evidence]:

        patterns = (
            r"\bremote\b",
            r"\bfully remote\b",
            r"\bremote position\b",
            r"\bwork from home\b",
        )

        for pattern in patterns:

            match = re.search(
                pattern,
                document.raw_content,
                flags=re.IGNORECASE,
            )

            if not match:
                continue

            supporting_text = self._find_supporting_line(
                document.raw_content,
                match.start(),
            )

            return [
                Evidence(
                    category=EvidenceCategory.REMOTE_POLICY,
                    value="Remote",
                    supporting_text=supporting_text,
                    source_document_id=document.id,
                    extracted_by="JobEvidenceExtractor",
                )
            ]

        return []

    @staticmethod
    def _find_supporting_line(
        content: str,
        position: int,
    ) -> str:

        line_start = content.rfind("\n", 0, position) + 1
        line_end = content.find("\n", position)

        if line_end == -1:
            line_end = len(content)

        return content[line_start:line_end].strip()