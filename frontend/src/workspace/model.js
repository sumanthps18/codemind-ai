export const geminiNotice =
  'On the free tier, Google may use submitted questions and code to improve its products. Do not send sensitive or confidential information.'

export function modelPreferences({ llm_provider, llm_model, provider }) {
  let available = null
  if (llm_model) {
    // Older profiles only supported model answers. Never infer consent to Gemini.
    const legacy = llm_provider === undefined && provider !== 'gemini' && !/gemini/i.test(llm_model)
    if (llm_provider === 'gemini') available = 'gemini'
    else if (llm_provider === 'openai' || legacy) available = 'model'
  }
  const activeProvider = available === provider ? available : null
  const paused = !llm_provider && !llm_model && (provider === 'model' || provider === 'gemini')
  const saved = paused ? provider : activeProvider || 'evidence'
  return { available, activeProvider, saved }
}
