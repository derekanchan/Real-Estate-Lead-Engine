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
            r"^\s*#*\s*(?:compensation(?:\s+(?:overview|structure|philosophy|strategy|bands?|ranges?))?|salary\s+(?:bands?|ranges?|structure|information)|total\s+rewards|pay\s+(?:and\s+benefits|transparency|ranges?)|benefits\s+(?:overview|and\s+perks)?)\b",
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