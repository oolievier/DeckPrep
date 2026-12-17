export type Track = {
  id: number
  path: string
  filename: string
  title?: string
  artist?: string
  album?: string
  duration?: number
  bpm?: number
  bpm_confidence?: number
  musical_key?: string
  camelot?: string
  key_confidence?: number
  energy?: number
  energy_curve?: {t:number; v:number}[]
  beats?: number[]
  segments?: {name:string; start:number; end:number; confidence:number}[]
  waveform?: number[]
  analysis_status?: string
  analysis_error?: string
  cues?: Cue[]
  cue_count?: number
}

export type Cue = {
  id: number
  track_id: number
  name: string
  time: number
  color: string
  source: string
  kind: string
}

export type SetlistItem = {
  item_id: number
  position: number
  locked: boolean
  track: Track
  transition_to_next?: TransitionScore
}

export type Setlist = { id:number; name:string; mode:string; created_at?:string; track_count?:number }

export type TransitionScore = { score:number; label:string; reasons:string[]; bpm:number; key:number; energy:number }

export type TransitionPlan = {
  from_track: any
  to_track: any
  score: TransitionScore
  technique: string
  points: { a_mix_out:number; b_mix_in:number; a_window_start:number; a_window_end:number; b_window_start:number; b_window_end:number; blend_bars:number; beat_aligned?:boolean; phase_error_ms?:number }
  beat_alignment?: { source_bpm:number; target_bpm:number; rate:number; pitch_percent:number; beat_interval_a:number; beat_interval_b:number }
  steps: {at:string; action:string; detail:string}[]
  warnings: string[]
  timeline: {t:number; action:string; label:string}[]
  text_summary: string
}

export type ClubMixEvent = {
  at: number
  event: string
  track?: string
  track_id?: number
  from?: string
  to?: string
  from_id?: number
  to_id?: number
  seconds?: number
  overlap_seconds?: number
  swap_at?: number
  a_start?: number
  b_start?: number
  layer?: { track:string; track_id?:number; starts_at:number; bars:number; max_gain:number }
}

export type ClubMixTrackDetail = {
  index: number
  id: number
  title: string
  bpm: number
  camelot: string | null
  duration: number
  mix_in: number
  mix_out: number
  pitch_percent: number
}

export type ClubMixTransition = {
  from: string
  to: string
  from_id?: number
  to_id?: number
  bars: number
  key_label: string
  key_score: number
  notes: string[]
}

export type ClubMix = {
  path: string
  url: string
  metadata: {
    setlist_id: number
    master_bpm: number
    bar_seconds: number
    duration_seconds: number
    tracks: string[]
    track_details: ClubMixTrackDetail[]
    pitch_percent: number[]
    events: ClubMixEvent[]
    transitions: ClubMixTransition[]
    warnings: string[]
    three_deck_layers: number
  }
}

// The backend runs on the user's own machine. When the UI is served from Vercel,
// relative /api paths would hit Vercel (404), so use the loopback origin instead.
// Browsers treat http://localhost as a secure origin, so this works from HTTPS.
const LOOPBACK_HOSTS = ['localhost', '127.0.0.1', '0.0.0.0', '[::1]']
const DEFAULT_REMOTE_BASE = 'http://localhost:8000'
const STORAGE_KEY = 'deckprep_api_base'

function normalizeBase(base: string): string {
  return base.trim().replace(/\/+$/, '')
}

export function getApiBase(): string {
  const envBase = (import.meta as any).env?.VITE_API_BASE
  if (envBase) return normalizeBase(String(envBase))
  try {
    const stored = localStorage.getItem(STORAGE_KEY)
    if (stored) return normalizeBase(stored)
  } catch { /* localStorage may be unavailable */ }
  if (typeof location !== 'undefined' && !LOOPBACK_HOSTS.includes(location.hostname)) {
    return DEFAULT_REMOTE_BASE
  }
  return '' // same-origin (Vite dev proxy)
}

export function setApiBase(base: string): void {
  const normalized = normalizeBase(base)
  if (normalized) localStorage.setItem(STORAGE_KEY, normalized)
  else localStorage.removeItem(STORAGE_KEY)
}

export function apiUrl(path: string): string {
  return `${getApiBase()}${path}`
}

function friendlyNetworkError(error: unknown): Error {
  const base = getApiBase() || location.origin
  return new Error(
    `Cannot reach the DeckPrep backend at ${base}. ` +
    `Start it with: cd DeckPrep && ./scripts/run-dev.sh ` +
    `(or set the Backend URL in Settings). Details: ${error instanceof Error ? error.message : String(error)}`
  )
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(apiUrl(url), init)
  } catch (e) {
    throw friendlyNetworkError(e)
  }
  if (!res.ok) {
    const text = await res.text()
    if (res.status === 404 && text.includes('The page could not be found')) {
      throw new Error(`No backend at ${getApiBase() || location.origin}. Start the local backend with ./scripts/run-dev.sh`)
    }
    throw new Error(text || res.statusText)
  }
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) return res.json()
  return (await res.text()) as any
}

export const api = {
  tracks: () => req<{tracks: Track[]}>('/api/tracks'),
  track: (id:number) => req<Track>(`/api/tracks/${id}`),
  upload: async (files: File[]) => {
    const fd = new FormData()
    files.forEach(f => fd.append('files', f))
    return req<{ok:boolean; track_ids:number[]; count:number}>('/api/tracks/upload', { method:'POST', body: fd })
  },
  analyze: (id:number) => req(`/api/tracks/${id}/analyze`, { method:'POST' }),
  updateTrack: (id:number, payload: Partial<Track>) => req<Track>(`/api/tracks/${id}`, { method:'PATCH', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) }),
  addCue: (trackId:number, payload: Partial<Cue>) => req<Cue>(`/api/tracks/${trackId}/cues`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) }),
  updateCue: (cueId:number, payload: Partial<Cue>) => req<Cue>(`/api/cues/${cueId}`, { method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) }),
  deleteCue: (cueId:number) => req(`/api/cues/${cueId}`, { method:'DELETE' }),
  audioUrl: (id:number) => apiUrl(`/api/tracks/${id}/audio`),
  exportDownloadUrl: (filename:string) => apiUrl(`/api/exports/${encodeURIComponent(filename)}`),

  setlists: () => req<{setlists: Setlist[]}>('/api/setlists'),
  createSetlist: (name:string, mode:string) => req<Setlist>('/api/setlists', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name, mode}) }),
  getSetlist: (id:number) => req<{setlist:Setlist; items:SetlistItem[]}>(`/api/setlists/${id}`),
  setSetlistItems: (id:number, trackIds:number[]) => req<{setlist:Setlist; items:SetlistItem[]}>(`/api/setlists/${id}/items`, { method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify({track_ids: trackIds}) }),
  generateSetlist: (id:number, mode:string, trackIds?:number[]) => req<{setlist:Setlist; items:SetlistItem[]}>(`/api/setlists/${id}/generate`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode, track_ids: trackIds}) }),
  perfectOrder: (id:number, mode:string, respectLocks:boolean) => req<{track_ids:number[]; score:number; evaluated:number; mode:string; locked:number[]}>(`/api/setlists/${id}/perfect-order`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({mode, respect_locks: respectLocks}) }),
  transitionPreviewUrl: (fromId:number, toId:number) => apiUrl(`/api/transitions/preview?from_id=${fromId}&to_id=${toId}`),
  clubMix: (setlistId:number, maxTracks?:number) => req<ClubMix>(`/api/setlists/${setlistId}/club-mix${maxTracks ? `?max_tracks=${maxTracks}` : ''}`, { method:'POST' }),
  clubMixUrl: (name:string) => apiUrl(`/api/club-mixes/${encodeURIComponent(name)}`),
  deleteSetlist: (id:number) => req(`/api/setlists/${id}`, { method:'DELETE' }),

  transition: (fromId:number, toId:number) => req<TransitionPlan>(`/api/transitions?from_id=${fromId}&to_id=${toId}`),

  exportSetlist: (id:number, targets:string[]) => req<{ok:boolean; files:string[]; download_base:string}>(`/api/setlists/${id}/export`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({targets}) }),

  health: () => req<{ok:boolean; name:string}>('/api/health'),
  settings: () => req<any>('/api/settings'),
  saveSettings: (payload:any) => req<any>('/api/settings', { method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) }),
}

export function fmtTime(sec?: number) {
  if (sec === undefined || sec === null || Number.isNaN(sec)) return '--:--'
  const s = Math.max(0, Math.floor(sec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${String(m).padStart(2,'0')}:${String(r).padStart(2,'0')}`
}
