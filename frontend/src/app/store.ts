import { create } from 'zustand'

interface UIState {
  dark: boolean
  switchTheme: () => void
  drafts: Record<string, string>
  lastChat: number | null
  setDraft: (key: string, text: string) => void
  clearOperator: () => void
}

// Unsent text stays in memory. Persist only the colour preference.
export const useUI = create<UIState>((set) => ({
  dark: localStorage.getItem('theme') === 'dark',
  switchTheme: () =>
    set(({ dark }) => {
      localStorage.setItem('theme', dark ? 'light' : 'dark')
      return { dark: !dark }
    }),
  drafts: {},
  lastChat: null,
  setDraft: (key, text) => set(({ drafts }) => ({ drafts: { ...drafts, [key]: text } })),
  clearOperator: () =>
    set(({ drafts }) => ({
      drafts: Object.fromEntries(Object.entries(drafts).filter(([key]) => !key.startsWith('op:'))),
    })),
}))
