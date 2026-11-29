// Local templates only: choosing one makes no request and still needs preview and consent.

export interface Preset { label: string; job: string; criteria: [string, string][] }

export const PRESETS: Record<string, Preset> = {
  backend: {
    label: "Backend intern",
    job: "Backend engineering intern: build and maintain HTTP APIs, design relational data, and keep writes safe under concurrent use.",
    criteria: [
      ["API design", "Explain how endpoints, validation and error responses were designed, with trade-offs."],
      ["Databases", "Describe schema design, constraints, transactions or migrations used in real work."],
      ["Debugging", "Walk through a real bug: how it was found, the cause and the fix."],
    ],
  },
  frontend: {
    label: "Frontend intern",
    job: "Frontend engineering intern: build accessible, responsive user interfaces and connect them to APIs.",
    criteria: [
      ["UI building", "Explain how components, state and layout were built for a real feature."],
      ["API integration", "Describe how the interface called APIs and handled loading and error states."],
      ["Accessibility", "Describe concrete steps taken for keyboard use, labels or contrast."],
    ],
  },
  ml: {
    label: "ML / AI intern",
    job: "ML / AI engineering intern: build and evaluate model-backed features, including retrieval and LLM output checks.",
    criteria: [
      ["Retrieval", "Explain how documents were chunked, embedded and retrieved, and why."],
      ["Evaluation", "Describe how model output quality was measured and what the results showed."],
      ["LLM safety", "Explain checks against invented output, prompt injection or unsafe use."],
    ],
  },
};
