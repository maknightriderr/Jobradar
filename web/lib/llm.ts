// Free-tier LLM: Gemini first, Groq fallback. Returns parsed JSON.
export async function llmJson<T>(system: string, prompt: string): Promise<T> {
  const errors: string[] = [];
  if (process.env.GEMINI_API_KEY) {
    const model = process.env.GEMINI_MODEL || "gemini-2.5-flash";
    const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-goog-api-key": process.env.GEMINI_API_KEY },
      body: JSON.stringify({
        systemInstruction: { parts: [{ text: system }] },
        contents: [{ role: "user", parts: [{ text: prompt }] }],
        generationConfig: { responseMimeType: "application/json", temperature: 0.2 },
      }),
    });
    if (r.ok) {
      const data = await r.json();
      return JSON.parse(data.candidates[0].content.parts[0].text) as T;
    }
    errors.push(`Gemini ${r.status}`);
  }
  if (process.env.GROQ_API_KEY) {
    const r = await fetch("https://api.groq.com/openai/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.GROQ_API_KEY}` },
      body: JSON.stringify({
        model: process.env.GROQ_MODEL || "llama-3.3-70b-versatile",
        messages: [
          { role: "system", content: system },
          { role: "user", content: prompt },
        ],
        response_format: { type: "json_object" },
        temperature: 0.2,
      }),
    });
    if (r.ok) {
      const data = await r.json();
      return JSON.parse(data.choices[0].message.content) as T;
    }
    errors.push(`Groq ${r.status}`);
  }
  throw new Error(errors.length ? `AI request failed (${errors.join(", ")})` : "Set GEMINI_API_KEY to analyse your resume");
}

export type ResumeProfile = {
  headline: string;
  years_exp: number | null;
  skills: string[];
  search_keywords: string[];
};

export const RESUME_SYSTEM = `Extract a structured profile from the resume. Respond ONLY with JSON:
{"headline": "<one-line professional summary, e.g. 'Backend Python developer, 4 yrs, fintech'>",
 "years_exp": <total years of professional experience as a number, or null>,
 "skills": [<up to 30 concrete skills, tools, languages, frameworks; short canonical names>],
 "search_keywords": [<3-5 job titles this person should search for, most suitable first>]}`;
