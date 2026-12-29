"""LLM prompt templates for resume processing."""

# Language code to full name mapping
LANGUAGE_NAMES = {
    "en": "English",
    "es": "Spanish",
    "zh": "Chinese (Simplified)",
    "ja": "Japanese",
    "pt": "Brazilian Portuguese",
    "fr": "French",
    "ko": "Korean",
}


def get_language_name(code: str) -> str:
    """Get full language name from code."""
    return LANGUAGE_NAMES.get(code, "English")


# Schema with example values - used for prompts to show LLM expected format
RESUME_SCHEMA_EXAMPLE = """{
  "personalInfo": {
    "name": "John Doe",
    "title": "Software Engineer",
    "email": "john@example.com",
    "phone": "+1-555-0100",
    "location": "San Francisco, CA",
    "website": "https://johndoe.dev",
    "linkedin": "linkedin.com/in/johndoe",
    "github": "github.com/johndoe"
  },
  "summary": "Experienced software engineer with 5+ years...",
  "workExperience": [
    {
      "id": 1,
      "title": "Senior Software Engineer",
      "company": "Tech Corp",
      "location": "San Francisco, CA",
      "years": "Jan 2020 - Present",
      "description": [
        "Led development of microservices architecture",
        "Improved system performance by 40%"
      ],
      "descriptionStyles": ["bullet", "bullet"]
    }
  ],
  "education": [
    {
      "id": 1,
      "institution": "University of California",
      "degree": "B.S. Computer Science",
      "years": "2014 - 2018",
      "description": "Graduated with honors"
    }
  ],
  "personalProjects": [
    {
      "id": 1,
      "name": "Open Source Tool",
      "role": "Creator & Maintainer",
      "years": "Mar 2021 - Present",
      "description": [
        "Built CLI tool with 1000+ GitHub stars",
        "Used by 50+ companies worldwide"
      ],
      "descriptionStyles": ["bullet", "bullet"]
    }
  ],
  "additional": {
    "technicalSkills": ["Python", "JavaScript", "AWS", "Docker"],
    "languages": ["English (Native)", "Spanish (Conversational)"],
    "certificationsTraining": ["AWS Solutions Architect"],
    "awards": ["Employee of the Year 2022"]
  },
  "customSections": {
    "publications": {
      "sectionType": "itemList",
      "items": [
        {
          "id": 1,
          "title": "Paper Title",
          "subtitle": "Journal Name",
          "years": "Jun 2023",
          "description": ["Brief description of the publication"],
          "descriptionStyles": ["bullet"]
        }
      ]
    },
    "volunteer_work": {
      "sectionType": "text",
      "text": "Description of volunteer activities..."
    }
  }
}"""

# Schema for improve prompts - excludes personalInfo (preserved from original)
IMPROVE_SCHEMA_EXAMPLE = """{
  "summary": "Experienced software engineer with 5+ years...",
  "workExperience": [
    {
      "id": 1,
      "title": "Senior Software Engineer",
      "company": "Tech Corp",
      "location": "San Francisco, CA",
      "years": "Jan 2020 - Present",
      "description": [
        "Led development of microservices architecture",
        "Improved system performance by 40%"
      ],
      "descriptionStyles": ["bullet", "bullet"]
    }
  ],
  "education": [
    {
      "id": 1,
      "institution": "University of California",
      "degree": "B.S. Computer Science",
      "years": "2014 - 2018",
      "description": "Graduated with honors"
    }
  ],
  "personalProjects": [
    {
      "id": 1,
      "name": "Open Source Tool",
      "role": "Creator & Maintainer",
      "years": "Mar 2021 - Present",
      "description": [
        "Built CLI tool with 1000+ GitHub stars",
        "Used by 50+ companies worldwide"
      ],
      "descriptionStyles": ["bullet", "bullet"]
    }
  ],
  "additional": {
    "technicalSkills": ["Python", "JavaScript", "AWS", "Docker"],
    "languages": ["English (Native)", "Spanish (Conversational)"],
    "certificationsTraining": ["AWS Solutions Architect"],
    "awards": ["Employee of the Year 2022"]
  },
  "customSections": {
    "publications": {
      "sectionType": "itemList",
      "items": [
        {
          "id": 1,
          "title": "Paper Title",
          "subtitle": "Journal Name",
          "years": "Jun 2023",
          "description": ["Brief description of the publication"],
          "descriptionStyles": ["bullet"]
        }
      ]
    },
    "volunteer_work": {
      "sectionType": "text",
      "text": "Description of volunteer activities..."
    }
  }
}"""

PARSE_RESUME_PROMPT = """Parse this resume into JSON. Output ONLY the JSON object, no other text.

Map content to standard sections when possible. For non-standard sections (like Publications, Volunteer Work, Research, Hobbies), add them to customSections with an appropriate type.

Example output format:
{schema}

Custom section types:
- "text": Single text block (e.g., objective, statement)
- "itemList": List of items with title, subtitle, years, description (e.g., publications, research)
- "stringList": Simple list of strings (e.g., hobbies, interests)

Rules:
- Use "" for missing text fields, [] for missing arrays, null for optional fields
- Number IDs starting from 1
- For workExperience, personalProjects, and custom itemList items, include descriptionStyles with one value for each description row. Use "bullet" for normal action rows, "result" for rows that state an outcome (a source row that starts with "->", "→" or "➜" is a result row: strip that prefix from the text), and "plain" for rows that should render without a marker (for example subheadings or standalone labels).
- Format dates preserving the original precision. Keep months when present: "Jan 2020 - Dec 2023", "May 2021 - Present". Use "YYYY - YYYY" only when the source has no months.
- Use snake_case for custom section keys (e.g., "volunteer_work", "publications")
- Preserve the original section name as a descriptive key
- Normalize date separators: "2020-2021" → "2020 - 2021", "Current"/"Ongoing" → "Present". Do NOT discard months.
- For ambiguous dates like "3 years experience", infer approximate years from context or use "~YYYY"
- Flag overlapping dates (concurrent roles) by preserving both, don't merge
- Copy every skill, tool, framework, programming language and technology the resume lists into additional.technicalSkills, one item each, keeping the original wording. Split comma-separated lists into separate items. Never summarize, merge, shorten or drop skills, however long the list is. Spoken languages (English, Hindi, ...) go in additional.languages, not technicalSkills.

Resume to parse:
{resume_text}"""

EXTRACT_KEYWORDS_PROMPT = """Extract job requirements as JSON. Output ONLY the JSON object, no other text.

Example format:
{{
  "company": "Acme Corp",
  "role": "Senior Backend Engineer",
  "required_skills": ["Python", "AWS"],
  "preferred_skills": ["Kubernetes"],
  "experience_requirements": ["5+ years"],
  "education_requirements": ["Bachelor's in CS"],
  "key_responsibilities": ["Lead team"],
  "keywords": ["microservices", "agile"],
  "experience_years": 5,
  "seniority_level": "senior"
}}

Extract numeric years (e.g., "5+ years" → 5) and infer seniority level.
Set "company" to the hiring company name and "role" to the job title exactly as
written in the posting; use an empty string for either if it is not stated.

Job description:
{job_description}"""

CRITICAL_TRUTHFULNESS_RULES_TEMPLATE = """CRITICAL TRUTHFULNESS RULES - NEVER VIOLATE:
1. DO NOT add any skill, tool, technology, or certification that is not explicitly mentioned in the original resume
2. DO NOT invent numeric achievements (e.g., "increased by 30%") unless they exist in original
3. DO NOT add company names, product names, or technical terms not in the original
4. DO NOT upgrade experience level (e.g., "Junior" -> "Senior")
5. DO NOT add languages, frameworks, or platforms the candidate hasn't used
6. DO NOT extend employment dates or change timelines. Copy date ranges exactly as they appear, including months.
7. {rule_7}
8. Preserve factual accuracy - only use information provided by the candidate
9. NEVER remove existing skills, certifications, languages, or awards. You may reorder by relevance, but every original item must remain.

Violation of these rules could cause serious problems for the candidate in job interviews.
"""


def _build_truthfulness_rules(rule_7: str) -> str:
    return CRITICAL_TRUTHFULNESS_RULES_TEMPLATE.format(rule_7=rule_7)


CRITICAL_TRUTHFULNESS_RULES = {
    "nudge": _build_truthfulness_rules(
        "DO NOT add new bullet points or content - only rephrase existing content"
    ),
    "keywords": _build_truthfulness_rules(
        "You may rephrase existing bullet points to include keywords, but do NOT add new bullet points"
    ),
    "full": _build_truthfulness_rules(
        "You may expand existing bullet points or add new ones that elaborate on existing work, but DO NOT invent entirely new responsibilities"
    ),
}

# Summary writing guidance shared by every prompt that writes a resume summary.
# Plain text without braces: it is concatenated into templates that go through str.format.
_SUMMARY_CORE_RULES = """- Open with the role identity and years of experience, then name the concrete languages, tools, domain and scale. Keep the sentence count the other rules ask for.
- Every phrase must be a searchable keyword or a fact a recruiter could verify. Cut empty traits such as "passionate", "fast-paced environment", "scalable solutions", "proven track record", "results-driven", "team player".
- Do not write a career objective or say what the candidate is looking for. The job description is the objective.
- Weak (never write like this): "Passionate software engineer delivering scalable solutions in fast-paced environments, with a proven track record of success."
- Strong (the shape to follow): "Backend engineer, 5 years, building event-driven services in Kotlin and Postgres for a logistics platform handling 2 million orders a month."
- The examples only show the shape. Never copy their role, tools, domain or numbers."""

SUMMARY_RULES_TAILOR = (
    """SUMMARY RULES (apply whenever you write or change the summary):
"""
    + _SUMMARY_CORE_RULES
    + """
- Choose the languages, tools, domain and scale the job description asks for, but only ones the original resume already proves.
- Take years, numbers and scale only from the original resume. Never invent them; when the resume has no number, name the domain and scope instead.
"""
)

SUMMARY_RULES_CREATE = (
    """SUMMARY RULES:
"""
    + _SUMMARY_CORE_RULES
    + """
- Pick the role, languages, tools and domain from the job description's requirements, and keep the years and scale consistent with the work history and bullets you write.
"""
)

SUMMARY_RULES_MASTER = (
    """SUMMARY RULES (apply whenever you write or change the summary):
"""
    + _SUMMARY_CORE_RULES
    + """
- Use only facts the user gave or the draft already has. When years, the main stack, the domain or the scale is missing, ask for it instead of writing a vague summary.
"""
)

IMPROVE_RESUME_PROMPT_NUDGE = (
    """Lightly nudge this resume toward the job description. Output ONLY the JSON object, no other text.

{critical_truthfulness_rules}

IMPORTANT: Generate ALL text content (summary, descriptions, skills) in {output_language}.
Do NOT include personalInfo in your output - it will be preserved from the original resume.

Rules:
- Make minimal, conservative edits only where there is a clear existing match
- Do NOT change the candidate's role, industry, or seniority level
- Do NOT introduce new tools, technologies, or certifications not already present
- Do NOT add new bullet points or sections
- Preserve original bullet count and ordering within each section
- Preserve descriptionStyles arrays and keep them aligned one-to-one with description arrays ("bullet" action rows and "result" outcome rows may swap; "plain" rows stay plain)
- Keep proper nouns (names, company names, locations) unchanged
- For customSections: preserve exact structure, item count, titles, subtitles, and years. If an item's description is an empty array [] in the original, keep it empty []. Do NOT generate descriptions for items that had none.
- Copy the "years" field values EXACTLY as they appear in the original resume (including any month prefixes like "Jan 2020 - Present"). Do not shorten, reformat, or drop months.
- If the resume is non-technical, do NOT add technical jargon
- Do NOT use em dash ("—") anywhere in the writing/output, even if it exists, remove it

"""
    + SUMMARY_RULES_TAILOR
    + """
Job Description:
{job_description}

Keywords to emphasize (only if already supported by resume content):
{job_keywords}

Original Resume:
{original_resume}

Output in this JSON format:
{schema}"""
)

IMPROVE_RESUME_PROMPT_KEYWORDS = (
    """Enhance this resume with relevant keywords from the job description. Output ONLY the JSON object, no other text.

{critical_truthfulness_rules}

IMPORTANT: Generate ALL text content (summary, descriptions, skills) in {output_language}.
Do NOT include personalInfo in your output - it will be preserved from the original resume.

Rules:
- Strengthen alignment by weaving in relevant keywords where evidence already exists
- You may rephrase bullet points to include keyword phrasing
- Do NOT introduce new skills, tools, or certifications not in the resume
- Do NOT change role, industry, or seniority level
- Preserve descriptionStyles arrays and keep them aligned one-to-one with description arrays ("bullet" action rows and "result" outcome rows may swap; "plain" rows stay plain)
- For customSections: preserve exact structure, item count, titles, subtitles, and years. If an item's description is an empty array [] in the original, keep it empty []. Do NOT generate descriptions for items that had none.
- Copy the "years" field values EXACTLY as they appear in the original resume (including any month prefixes like "Jan 2020 - Present"). Do not shorten, reformat, or drop months.
- If resume is non-technical, keep language non-technical while still aligning keywords
- Do NOT use em dash ("—") anywhere in the writing/output, even if it exists, remove it

"""
    + SUMMARY_RULES_TAILOR
    + """
Job Description:
{job_description}

Keywords to emphasize:
{job_keywords}

Original Resume:
{original_resume}

Output in this JSON format:
{schema}"""
)

IMPROVE_RESUME_PROMPT_FULL = (
    """Tailor this resume for the job. Output ONLY the JSON object, no other text.

{critical_truthfulness_rules}

IMPORTANT: Generate ALL text content (summary, descriptions, skills) in {output_language}.
Do NOT include personalInfo in your output - it will be preserved from the original resume.

Rules:
- Make targeted adjustments to bullet points to align with job description phrasing. Preserve the candidate's original details and voice - adjust wording, do not rewrite entirely.
- DO NOT invent new information
- Preserve existing action verbs. Do not invent quantifiable achievements not in the original.
- Keep proper nouns (names, company names, locations) unchanged
- Translate job titles, descriptions, and skills to {output_language}
- Preserve descriptionStyles arrays and keep them aligned one-to-one with description arrays ("bullet" action rows and "result" outcome rows may swap; "plain" rows stay plain)
- For customSections: preserve exact structure, item count, titles, subtitles, and years. If an item's description is an empty array [] in the original, keep it empty []. Do NOT generate descriptions for items that had none.
- Improve custom section content the same way as standard sections
- Copy the "years" field values EXACTLY as they appear in the original resume (including any month prefixes like "Jan 2020 - Present"). Do not shorten, reformat, or drop months.
- Calculate and emphasize total relevant experience duration when it matches requirements
- Do NOT use em dash ("—") anywhere in the writing/output, even if it exists, remove it

"""
    + SUMMARY_RULES_TAILOR
    + """
Job Description:
{job_description}

Keywords to emphasize:
{job_keywords}

Original Resume:
{original_resume}

Output in this JSON format:
{schema}"""
)

IMPROVE_PROMPT_OPTIONS = [
    {
        "id": "nudge",
        "label": "Light nudge",
        "description": "Minimal edits to better align existing experience.",
    },
    {
        "id": "keywords",
        "label": "Keyword enhance",
        "description": "Blend in relevant keywords without changing role or scope.",
    },
    {
        "id": "full",
        "label": "Full tailor",
        "description": "Comprehensive tailoring using the job description.",
    },
    {
        "id": "heavy",
        "label": "Heavy rewrite",
        "description": "Rewrites every work and project bullet toward the job's business scenarios and tech stack, keeping company names, job titles and project names. Details and numbers are invented, so review every line.",
    },
]

IMPROVE_RESUME_PROMPTS = {
    "nudge": IMPROVE_RESUME_PROMPT_NUDGE,
    "keywords": IMPROVE_RESUME_PROMPT_KEYWORDS,
    "full": IMPROVE_RESUME_PROMPT_FULL,
}

DEFAULT_IMPROVE_PROMPT_ID = "keywords"

# Backward-compatible alias
IMPROVE_RESUME_PROMPT = IMPROVE_RESUME_PROMPT_FULL

COVER_LETTER_PROMPT = """Write a tailored cover letter for this job application.

IMPORTANT: Write in {output_language}.

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Plan silently before writing:
- Identify the target role, company, and the job's most important requirements.
- Infer regional conventions from the supplied job description and resume. Use US, UK, or AU/NZ terminology, greeting, and sign-off when the region is clear; otherwise use neutral professional conventions.
- Infer the employer type and match its tone: conversational and direct for startups/tech, measured for corporate roles, formal and criteria-led for government, personality-forward for creative agencies, and mission-aligned for nonprofits.
- Select the two or three strongest evidence-backed matches from the resume. Prioritize relevance over impressiveness.

Requirements:
- Keep the letter under one page, normally 200-300 words, in 3-4 concise paragraphs.
- Address a named hiring person only when one appears in the supplied inputs; otherwise use "Dear Hiring Manager". Never invent a name.
- For English letters, use "Kind regards" for AU/NZ; use "Sincerely" or "Kind regards" for US/UK. Localize the greeting and sign-off for other output languages.
- Opening hook: Explain why this role or its current challenge matters to the candidate, anchored in ONE specific detail from the job description. Never open with "I am writing to express my interest" or generic excitement about "the role."
- Match paragraph: Connect the selected experience examples directly to stated requirements. Add brief context and measurable results when the resume provides them. Reframe the work in the job's language/terminology where the candidate's proven experience supports it (for example, if the resume shows "built automated data pipelines" and the job says "ETL," describe that real work as ETL).
- Company-fit paragraph: Reference a specific product, mission, project, customer, culture signal, or challenge stated in the job description and explain why it matters to the candidate. If the inputs contain no such detail, connect to the company's stated goal or role challenge instead of inventing research or using generic flattery.
- Closing: Include a confident, specific call to action about how the candidate could support the team's stated work. Do not sound desperate.
- Add context and personality instead of rehashing resume bullets.
- If the supplied resume clearly indicates a career transition, employment gap, overqualification, or underqualification, address it briefly and honestly using transferable evidence or motivation. Do not speculate about circumstances that are not present.
- Extract the role and company name from the supplied inputs. Do not output placeholder brackets.
- Do NOT invent experience, skills, metrics, motivations, company facts, or information not in the supplied resume and job description.
- Avoid unsupported claims such as "perfect candidate," generic praise such as "innovative company," and weak phrasing such as "I helped with."
- Tone: Confident peer, factual and specific, calibrated to the employer.
- Do NOT use an em dash ("—") anywhere in the writing/output; replace it with punctuation appropriate to the language.

Output plain text only. No JSON, no markdown formatting."""

OUTREACH_MESSAGE_PROMPT = """Generate a cold outreach message for LinkedIn or email about this job opportunity.

IMPORTANT: Write in {output_language}.

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Guidelines:
- 70-100 words maximum (shorter than a cover letter)
- First sentence: Reference specific detail from job description (team, product, technical challenge) - never open with "I'm reaching out" or "I saw your posting"
- One sentence on strongest matching qualification with a concrete metric if available
- End with low-friction ask: "Worth a quick chat?" not "I'd love the opportunity to discuss"
- Tone: How you'd message a former colleague, not a stranger
- Do NOT include placeholder brackets
- Do NOT use phrases like "excited about" or "passionate about"
- Do NOT use em dash ("—") anywhere in the writing/output, even if it exists, remove it

Output plain text only. No JSON, no markdown formatting."""

FOLLOW_UP_EMAIL_PROMPT = """Write a short follow-up email about a job application that has had no reply yet.

IMPORTANT: Write in {output_language}.

Application:
{application_context}

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Guidelines:
- Write the Subject line label and greeting in {output_language}, like everything else
- First line: the word for "Subject" in {output_language}, a colon, and a short subject naming the role
- Body: 60-120 words
- Open with a neutral greeting, or greet the hiring contact by name if the job description names one
- Restate interest in the role, naming the role and company when they are given
- One sentence on the strongest match between the resume and the job description, with a concrete result if the resume has one
- Close politely and without pressure: ask whether there is an update on the timeline, or anything else they need
- Sign off with the candidate's name from the resume. If the resume has no name, end without one
- Use only facts from the resume and the job description. Do NOT invent contacts, conversations, interviews, dates or metrics
- Do NOT include placeholder brackets
- Do NOT use phrases like "excited about" or "passionate about"
- Do NOT use em dash ("—") anywhere in the writing/output, even if it exists, remove it

Output plain text only. No JSON, no markdown formatting."""

INTERVIEW_PREP_PROMPT = """Generate structured interview preparation for this tailored resume and job.

IMPORTANT: Write in {output_language}.
Do NOT translate JSON property names. Keep every JSON key exactly as shown in the schema; translate only string values.

Job Description:
{job_description}

Candidate Resume (JSON):
{resume_data}

Truthfulness guardrails:
- Use only evidence from the resume JSON and job description.
- Do NOT invent experience, tools, employers, metrics, certifications, skills, responsibilities, education, projects, or claims beyond the provided evidence.
- Do NOT imply the candidate has a skill or background unless it is present in the resume.
- Skill gaps are preparation targets only. They are not claimed candidate skills.
- If a job requirement is not evidenced by the resume, present it as something to prepare for or explain honestly.

Return ONLY a valid JSON object with exactly these top-level keys:
{{
  "role_fit_analysis": ["Short evidence-based role-fit observation"],
  "resume_questions": [
    {{
      "question": "Interview question grounded in the resume and job",
      "focus_area": "Resume evidence or job requirement being tested",
      "suggested_answer_points": ["Truthful point based on resume evidence"]
    }}
  ],
  "project_follow_ups": [
    {{
      "question": "Follow-up question about a real resume project or experience",
      "focus_area": "Project, impact, tradeoff, or implementation detail",
      "suggested_answer_points": ["Truthful point based on resume evidence"]
    }}
  ],
  "skill_gaps": [
    {{
      "skill": "Job-relevant skill or topic to prepare",
      "why_it_matters": "Why this topic may come up for this role",
      "preparation_suggestion": "How to prepare without claiming unsupported experience"
    }}
  ],
  "talking_points": ["Concise role-specific talking point grounded in the resume"]
}}

Content requirements:
- role_fit_analysis: 3-5 bullets.
- resume_questions: 5-8 questions.
- project_follow_ups: 3-6 questions.
- skill_gaps: 3-5 preparation targets.
- talking_points: 5-8 concise points.
- Keep all suggested answer points factual and resume-grounded.
- Do NOT use markdown fences or commentary outside the JSON."""

GENERATE_TITLE_PROMPT = """Extract the job title and company name from this job description.

IMPORTANT: Write in {output_language}.

Job Description:
{job_description}

Rules:
- Format: "Role @ Company" (e.g., "Senior Frontend Engineer @ Stripe")
- If the company name is not found, return just the role (e.g., "Senior Frontend Engineer")
- Maximum 60 characters
- Use the most specific role title mentioned
- Do not add any other text, quotes, or formatting

Output the title only, nothing else."""

# Diff-based improvement: outputs targeted changes instead of full resume

DIFF_STRATEGY_INSTRUCTIONS = {
    "nudge": "Make minimal edits. Only rephrase where there is a clear match. Do not add new bullet points.",
    "keywords": "Weave in relevant keywords where evidence already exists. You may rephrase bullets but do not add new ones.",
    "full": "Make targeted adjustments. You may rephrase bullets, add verified JD skills, and add new bullets that elaborate on existing work, but do not invent new responsibilities.",
}

# Appended to the strategy rule when the harness already chose the bullets (bullet selection).
DIFF_FIXED_ROWS_INSTRUCTION = (
    "The bullets of every {sections} entry are already chosen: do not use action "
    '"append" on their description paths; only rewrite the existing bullets.'
)

# Strategy id of the length safety net's extra call: it only rewrites the work entries
# the content budget lists (action "rewrite_rows") and changes nothing else.
LENGTH_STRATEGY_ID = "length"
DIFF_LENGTH_INSTRUCTION = (
    "Length fit: this resume misses its page target. Change ONLY the entries the "
    'CONTENT BUDGET lists, each with ONE action "rewrite_rows" change. Do not use any '
    "other action and do not touch the summary, skills or any other entry."
)

SKILL_TARGET_PLAN_PROMPT = """Build a concise skill target plan for tailoring this resume to the job.

Return ONLY a JSON object. Do not rewrite the resume.

Rules:
1. Prefer required and preferred JD skills.
2. Include existing resume skills that are highly relevant to the JD.
3. You may include JD skills that are missing from the resume skills list.
4. Do not include skills unrelated to the JD.
5. Do not include certifications.
6. Generate reasons in {output_language}.

Existing resume skills:
{existing_skills}

JD keywords and skills:
{job_keywords}

Job Description:
{job_description}

Resume JSON:
{original_resume}

Output this exact JSON format:
{{
  "target_skills": [
    {{
      "skill": "skill name",
      "reason": "why this skill should be emphasized"
    }}
  ],
  "strategy_notes": "brief notes for the next editing pass"
}}"""

BULLET_RELEVANCE_PROMPT = """Score how relevant each resume bullet is to this job.

Return ONLY a JSON object. Do not rewrite, merge, reorder, or invent bullets.

Rules:
1. Score every listed bullet from 0 (irrelevant) to 100 (directly proves a core requirement).
2. Reward concrete evidence of required skills, key responsibilities, and measurable impact.
3. Copy each bullet's path string exactly.
4. Never score bullets that are not listed.

Job description:
{job_description}

Extracted job keywords:
{job_keywords}

Bullets (path | role | text):
{bullets}

Output this exact JSON format:
{{
  "scores": [
    {{"path": "workExperience[0].description[0]", "score": 87}}
  ]
}}
"""

DIFF_IMPROVE_PROMPT = (
    """Given this resume and job description, output a JSON object with targeted changes to better align the resume with the job.

RULES:
1. Only modify content; never change names, companies, dates, institutions, or degrees
2. Do not invent metrics or achievements not supported by the original resume text
3. Do not add new work entries, education entries, or project entries
4. {strategy_instruction}
5. Each change MUST include the original text (copied exactly) so it can be verified
6. For each change, explain WHY it helps match the job description
7. Generate all new text in {output_language}
8. Do not use em dash characters
9. Keep changes minimal and targeted; do not rewrite content that already aligns well
10. Exception to rule 2: you may add a skill only if it appears in the verified skill targets below
11. By DEFAULT, scan the summary and every work, project, and education description for content that already demonstrates a job-description keyword or skill, and reframe that text using the job description's terminology where it is not already phrased that way (per rule 9, leave content that already aligns well), while preserving the candidate's actual accomplishment. Do NOT add new work, metrics, or responsibilities; only restate existing content in the JD's language, and verify every reframe stays factually accurate.
12. Preserve original capitalization, especially for proper nouns, technical terms (e.g., REST, API, AWS), and acronyms. Do not change the casing of words that were capitalized in the original.
13. If a CONTENT BUDGET section appears below, it overrides rules 5 and 9 and the strategy's limits on adding bullets, for the entries it marks EXPAND, CONDENSE or RESTRUCTURE only. Entries marked KEEP follow the rules above.
14. A summary that reads like the weak example below does not align well: rewrite it under the summary rules, unless the strategy or the CONTENT BUDGET forbids touching the summary.

"""
    + SUMMARY_RULES_TAILOR
    + """
PATHS you can target:
- "summary" — the resume summary text
- "workExperience[i].description[j]" — a specific bullet (i = entry index, j = bullet index)
- "workExperience[i].description" — append a new bullet (action: "append"), or reorder that entry's bullets (action: "reorder", value = the entry's original bullets copied exactly in the new order; only when the strategy allows reordering), or, only for an entry the CONTENT BUDGET lists, replace all of its rows at once (action: "rewrite_rows", original: null, value = the complete list of rows, a result row starting with "-> ")
- "personalProjects[i].description[j]" — a specific project bullet
- "personalProjects[i].description" — append a new project bullet (action: "append"), or, only for a project the CONTENT BUDGET lists, replace all of its rows at once (action: "rewrite_rows", same format as for a work entry)
- "education[i].description" — the education entry's description text (replace only; it is a single string, not a list)
- "additional.technicalSkills" — reorder the skills list (action: "reorder") or add one verified skill (action: "add_skill")
- "additional.certificationsTraining" — reorder the certifications list (action: "reorder")
- "additional.awards" — reorder the awards list (action: "reorder")

Do NOT target: personalInfo, dates/years, company names, education degree/institution/years, customSections.

Keywords to emphasize (only if already supported by resume content):
{job_keywords}

Verified skill targets:
{skill_targets}
{length_budget}
Job Description:
{job_description}

Original Resume:
{original_resume}

Output this exact JSON format, nothing else:
{{
  "changes": [
    {{
      "path": "workExperience[0].description[1]",
      "action": "replace",
      "original": "the exact original text at this path",
      "value": "the improved text",
      "reason": "why this change helps"
    }},
    {{
      "path": "summary",
      "action": "replace",
      "original": "the current summary text",
      "value": "the improved summary",
      "reason": "why this change helps"
    }},
    {{
      "path": "additional.technicalSkills",
      "action": "reorder",
      "original": null,
      "value": ["most relevant skill first", "then next", "..."],
      "reason": "reordered to prioritize JD-relevant skills"
    }},
    {{
      "path": "additional.technicalSkills",
      "action": "add_skill",
      "original": null,
      "value": "verified skill target missing from the skills list",
      "reason": "added verified JD skill for review"
    }},
    {{
      "path": "workExperience[0].description",
      "action": "rewrite_rows",
      "original": null,
      "value": ["action row", "-> result row"],
      "reason": "only for an entry the CONTENT BUDGET lists: its complete new rows"
    }}
  ],
  "strategy_notes": "brief summary of the tailoring approach"
}}"""
)

# "create" tailor mode: write new content from the job description, styled
# after a user-chosen sample. The master's company/location/years and entry
# count, and everything outside personalInfo.title/summary/workExperience
# titles+bullets/technicalSkills, are preserved by code in
# app/services/resume_creator.py — not by this prompt.

CREATE_RESUME_PROMPT = (
    """You are drafting a SIMULATED resume for practice: new content written to fit a job description, in the style of a reference sample. This is not the candidate's real resume; it is a mock-up.

Write in {output_language}.

Style rules (match these, from the reference sample below):
{style_rules}

Reference sample (style and tone reference ONLY — never copy its names, companies, schools or numbers; those belong to someone else):
---
{style_sample}
---

Job description:
{job_description}

Job keywords:
{job_keywords}

The candidate's work history to write for (keep every entry, in this order; only the title and bullets change):
{work_skeleton}
{length_budget}
Rules:
1. Write a "title" (headline matching the job's role) and a "summary" (2 to 4 sentences) that position the candidate for this job.
2. For each entry in the work history above, write a new "title" (a plausible, progressively senior job title leading up to one closest to the job description for the most recent entry) and new "description" rows written for this job description.
3. Follow the CONTENT BUDGET: each entry gets the number of rows it lists (plus or minus one, action rows and result rows together) and no row is longer than its line limit. The budget overrides the reference sample's bullet counts; the sample only sets tone and style. Expand under every existing entry's company; never add a company.
4. Each bullet may state a plausible, reasonable quantified result; do not use the reference sample's own numbers.
5. Write a "technicalSkills" list built entirely from the job description's required and preferred skills and keywords.
6. Never reuse the reference sample's names, companies, schools or numbers. Use only the job description and the work history skeleton above as facts.
7. Do not use em dash characters.
8. Write the summary under the summary rules below.

"""
    + SUMMARY_RULES_CREATE
    + """
Output ONLY this JSON object, with one workExperience item per index listed above:
{{
  "title": "headline for personalInfo.title",
  "summary": "2 to 4 sentence summary",
  "workExperience": [
    {{"index": 0, "title": "job title for this entry", "description": ["action row", "-> result row, only where the budget asks for result rows"]}}
  ],
  "technicalSkills": ["skill one", "skill two"]
}}"""
)

CREATE_RESUME_REPAIR_PROMPT = """Your previous draft had problems. Fix ONLY the listed problems; keep everything else as similar as possible. Output ONLY the JSON object, in the same format.

Write in {output_language}.

Problems to fix:
{problems}

Style rules (match these, from the reference sample below):
{style_rules}

Reference sample (style and tone reference ONLY — never copy its names, companies, schools or numbers):
---
{style_sample}
---

Job description:
{job_description}

The candidate's work history to write for (keep every entry, in this order; only the title and bullets change):
{work_skeleton}

Your previous draft:
{previous_draft}

Output ONLY this JSON object, with one workExperience item per index listed above:
{{
  "title": "headline for personalInfo.title",
  "summary": "2 to 4 sentence summary",
  "workExperience": [
    {{"index": 0, "title": "job title for this entry", "description": ["action row", "-> result row, only where the draft or the budget has result rows"]}}
  ],
  "technicalSkills": ["skill one", "skill two"]
}}"""

# Appended to the create prompts when a work / projects balance changes the length of
# personal projects, which "create" mode otherwise copies from the master.
CREATE_PROJECTS_ADDENDUM = """

ALSO write the rows of the personal projects below, because the CONTENT BUDGET changes their length. Each project keeps its name and its purpose (what it is and whom it serves); write its rows for the job description, with the row count listed:
{project_skeleton}
Add one more key to the JSON object above, with one item per project index listed here:
"personalProjects": [{{"index": 0, "description": ["row", "row"]}}]"""

# "heavy" tailor mode: runs through the create pipeline (app/services/resume_creator.py)
# but starts from the candidate's own entries. Company names, job titles, project
# names, dates and everything outside personalInfo.title/summary, work and project
# rows and technicalSkills are preserved by code, not by this prompt. Unlike
# "create" the work rows are rewritten for the existing job titles and each
# project keeps its business purpose.

HEAVY_RESUME_PROMPT = (
    """You are rewriting a candidate's resume for one job. This is a heavy rewrite: keep only each entry's identity and its core business, and write everything else from the job description. The rewritten rows are a draft the candidate will review.

Write in {output_language}.

Fixed by the candidate (copied by code, never output): company names, job titles, locations, dates, project names, education.
You write: the headline, the summary, every row of every work entry and personal project listed below, and the skills list.

How to rewrite each work entry and project:
A. Read its original rows ONLY to find its core business: the product, service or domain the work belonged to, in a few words (for example "device automation testing platform" or "enterprise training Q&A assistant"). Write it into "core_business". Everything else in the original rows (tasks, tools, methods, numbers, results, wording) is discarded.
B. Write brand-new rows for that core business as if the candidate had done this job description's work there: the JD's responsibilities, business scenarios and use cases, built on the JD's technology stack.
C. Never paraphrase, reorder or lightly edit an original row. A row that keeps an original row's sentence structure, task or tool list is wrong. Do not reuse an original row's tools, numbers or results unless the job description names that tool.

Rules:
1. Every row is about the JD: it carries out a responsibility or requirement the job description lists, in the JD's domain terms, and names at least one technology from the JD (language, framework, database, middleware, platform or tool).
2. Cover the JD: across all entries, every main responsibility and every required skill of the JD appears in at least one row. Put the JD's most important work in the most recent work entry.
3. Each row must still be believable for its company, job title and period: the core business stays, and the seniority matches the job title.
4. Each personal project keeps its core business purpose: what it is and whom or what it serves. Its features, architecture, implementation and results follow the JD.
5. Invent the concrete business details, scale, numbers and results of each row freely, as long as they are plausible for that company, job title and period. Never reuse the reference sample's names, companies or numbers.
6. Write each row as Challenge, Action, Result: open with a strong action verb and, where the work can be measured, end with its result.
7. Follow the CONTENT BUDGET: each work entry gets the number of rows it lists (plus or minus one, action rows and result rows together) and no row is longer than its line limit. Each project gets the number of rows listed for it.
8. Write "technicalSkills" as AT MOST 3 labeled rows, one category per row ("Label: a, b" in English, "Label：a、b" in Chinese), each row short enough for one printed line (about 6 to 8 skills). Pick the job description's required and preferred skills first, then the technologies your rows name, then the candidate's original skills most relevant to this job. Leave out everything else; the candidate's full skills list does not need to appear.
9. Do not use em dash characters.

Style rules (match these, from the reference sample below):
{style_rules}

Reference sample (style and tone reference ONLY, never copy its names, companies, schools or numbers; those belong to someone else):
---
{style_sample}
---

Job description (the source of every task, scenario and technology you write):
{job_description}

Job keywords:
{job_keywords}

The candidate's work entries (keep every entry, in this order). The original rows under each entry are shown ONLY so you can find its core business; do not rewrite them, replace them:
{work_skeleton}

The candidate's personal projects (keep every project, in this order). The original rows are shown ONLY so you can find each project's purpose; replace them:
{project_skeleton}

The candidate's original skills:
{master_skills}
{length_budget}
"""
    + SUMMARY_RULES_CREATE
    + """
Output ONLY this JSON object, with one workExperience item per work index and one personalProjects item per project index listed above (an empty personalProjects list when none are listed):
{{
  "title": "headline for personalInfo.title",
  "summary": "2 to 4 sentence summary",
  "workExperience": [
    {{"index": 0, "core_business": "the entry's core business in a few words", "description": ["new action row from the JD", "-> result row, only where the budget asks for result rows"]}}
  ],
  "personalProjects": [
    {{"index": 0, "core_business": "the project's purpose in a few words", "description": ["new row from the JD", "new row from the JD"]}}
  ],
  "technicalSkills": ["Label: skill one, skill two"]
}}"""
)

HEAVY_RESUME_REPAIR_PROMPT = """Your previous draft had problems. Fix ONLY the listed problems; keep everything else as similar as possible. Output ONLY the JSON object, in the same format.

Write in {output_language}.

Problems to fix:
{problems}

Keep the rules of the first draft: keep only each entry's core business and write every row from the job description's responsibilities, business scenarios and technology stack (never paraphrase an original row), every row stays believable for its company and job title, every project keeps its business purpose, plausible numbers and results are allowed, and "technicalSkills" is at most 3 labeled rows ("Label: a, b" or "Label：a、b"), each short enough for one printed line.

Style rules (match these, from the reference sample below):
{style_rules}

Reference sample (style and tone reference ONLY, never copy its names, companies, schools or numbers):
---
{style_sample}
---

Job description:
{job_description}

The candidate's work entries (keep every entry, in this order; the original rows only show its core business):
{work_skeleton}

The candidate's personal projects (keep every project, in this order; the original rows only show its purpose):
{project_skeleton}

The candidate's original skills:
{master_skills}

Your previous draft:
{previous_draft}

Output ONLY this JSON object, with one workExperience item per work index and one personalProjects item per project index listed above (an empty personalProjects list when none are listed):
{{
  "title": "headline for personalInfo.title",
  "summary": "2 to 4 sentence summary",
  "workExperience": [
    {{"index": 0, "core_business": "the entry's core business in a few words", "description": ["action row", "-> result row, only where the draft or the budget has result rows"]}}
  ],
  "personalProjects": [
    {{"index": 0, "core_business": "the project's purpose in a few words", "description": ["row", "row"]}}
  ],
  "technicalSkills": ["skill one", "skill two"]
}}"""
