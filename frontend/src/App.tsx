import { useEffect, useMemo, useRef, useState } from 'react'
import { api, apiUrl, getApiBase, setApiBase, fmtTime, Track, Setlist, SetlistItem, TransitionPlan, Cue, ClubMix } from './lib/api'

type Page = 'library' | 'setlist' | 'transition' | 'export' | 'settings'

const logoSvg = (
  <svg className="brand-mark" viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <linearGradient id="lg" x1="0" x2="1">
        <stop offset="0%" stopColor="#7CFF6B"/>
        <stop offset="100%" stopColor="#4CC9FF"/>
      </linearGradient>
    </defs>
    <rect width="64" height="64" rx="14" fill="#171C22"/>
    <circle cx="23" cy="35" r="13" fill="none" stroke="#EAF2F8" strokeWidth="2.8"/>
    <circle cx="23" cy="35" r="8" fill="none" stroke="#556170" strokeWidth="1"/>
    <circle cx="23" cy="35" r="2.8" fill="#7CFF6B"/>
    <circle cx="43" cy="28" r="11" fill="none" stroke="url(#lg)" strokeWidth="2.8"/>
    <circle cx="43" cy="28" r="6.5" fill="none" stroke="#556170" strokeWidth="1"/>
    <circle cx="43" cy="28" r="2.4" fill="#4CC9FF"/>
    <path d="M37 17a8 8 0 0 1 11 6" fill="none" stroke="#7CFF6B" strokeWidth="2.2" strokeLinecap="round"/>
    <rect x="10" y="13" width="11" height="6" rx="2" fill="#7CFF6B"/>
  </svg>
)

function smooth01(x: number) {
  const c = Math.max(0, Math.min(1, x))
  return c * c * (3 - 2 * c)
}

function scoreClass(label?: string) {
  if (!label) return ''
  if (label === 'great') return 'score-great'
  if (label === 'ok') return 'score-ok'
  return 'score-risky'
}

function badgeForStatus(s?: string) {
  if (s === 'done') return <span className="pill good">analyzed</span>
  if (s === 'pending') return <span className="pill info">analyzing…</span>
  if (s === 'error') return <span className="pill bad">error</span>
  return <span className="pill">{s || 'unknown'}</span>
}

function Waveform({ waveform, duration, cues, currentTime, onSeek, height=140 }: { waveform?: number[]; duration?: number; cues?: Cue[]; currentTime?: number; onSeek?:(t:number)=>void; height?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const w = 1000
  const h = 100
  const pts = waveform && waveform.length ? waveform : Array.from({length:200}, (_,i)=>0.15 + 0.2*Math.abs(Math.sin(i/8)))
  const mid = h/2
  const step = w / pts.length
  const top = pts.map((v,i)=>`${(i*step).toFixed(2)},${(mid - v*45).toFixed(2)}`).join(' ')
  const bot = pts.slice().reverse().map((v,idx)=>{ const i = pts.length-1-idx; return `${(i*step).toFixed(2)},${(mid + v*45).toFixed(2)}` }).join(' ')
  const durationSafe = duration || 0
  const playPct = durationSafe > 0 ? Math.min(100, Math.max(0, ((currentTime||0) / durationSafe) * 100)) : 0

  const handleClick = (e: React.MouseEvent) => {
    if (!ref.current || !durationSafe || !onSeek) return
    const rect = ref.current.getBoundingClientRect()
    const x = Math.min(rect.width, Math.max(0, e.clientX - rect.left))
    onSeek((x / rect.width) * durationSafe)
  }

  return (
    <div className="waveform" ref={ref} style={{height}} onClick={handleClick} role="button" aria-label="Waveform seek">
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
        <defs>
          <linearGradient id="wf" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#7CFF6B" stopOpacity="0.95"/>
            <stop offset="100%" stopColor="#2f8f45" stopOpacity="0.75"/>
          </linearGradient>
        </defs>
        <rect x="0" y="0" width={w} height={h} fill="transparent" />
        <line x1="0" y1={mid} x2={w} y2={mid} stroke="#2a3340" strokeWidth="1" />
        <polygon points={`${top} ${bot}`} fill="url(#wf)" opacity="0.9" />
      </svg>
      {(cues||[]).map((c) => {
        const pct = durationSafe > 0 ? (c.time / durationSafe) * 100 : 0
        return (
          <div key={c.id} className="cue-marker" style={{ left: `${pct}%`, background: c.color, color: c.color }} title={`${c.name} @ ${fmtTime(c.time)}`}>
            <span className="tag">{c.name}</span>
          </div>
        )
      })}
      <div className="playhead" style={{left: `${playPct}%`}} />
    </div>
  )
}

export default function App() {
  const [page, setPage] = useState<Page>('library')
  const [tracks, setTracks] = useState<Track[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [selectedTrack, setSelectedTrack] = useState<Track | null>(null)
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState('')

  // setlist state
  const [setlists, setSetlists] = useState<Setlist[]>([])
  const [activeSetlistId, setActiveSetlistId] = useState<number | null>(null)
  const [activeSetlist, setActiveSetlist] = useState<{setlist:Setlist; items:SetlistItem[]} | null>(null)
  const [setlistMode, setSetlistMode] = useState('warmup_peak_cooldown')
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const [clubMix, setClubMix] = useState<ClubMix | null>(null)
  const [clubMixLoading, setClubMixLoading] = useState<'preview'|'full'|null>(null)
  const [clubMixError, setClubMixError] = useState('')
  const mixAudioRef = useRef<HTMLAudioElement>(null)
  const [mixTime, setMixTime] = useState(0)
  const [mixPlaying, setMixPlaying] = useState(false)
  const [selectedTransitionIdx, setSelectedTransitionIdx] = useState(0)
  const [demoProgress, setDemoProgress] = useState(0.5)

  // transition state
  const [plan, setPlan] = useState<TransitionPlan | null>(null)
  const [planLoading, setPlanLoading] = useState(false)
  const [animStep, setAnimStep] = useState(0)
  const [isPlayingAnim, setIsPlayingAnim] = useState(false)

  // player
  const audioRef = useRef<HTMLAudioElement>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [isPlaying, setIsPlaying] = useState(false)
  const previewRef = useRef<HTMLAudioElement>(null)
  const [previewPlaying, setPreviewPlaying] = useState(false)

  // export
  const [exportTargets, setExportTargets] = useState<Record<string, boolean>>({ json:true, csv:true, m3u8:true, rekordbox:true, mixxx:false, serato:false, virtualdj:false, pdf:true })
  const [exportResult, setExportResult] = useState<string>('')
  const [exportFiles, setExportFiles] = useState<string[]>([])

  // settings
  const [settings, setSettings] = useState<any>(null)
  const [settingsSaved, setSettingsSaved] = useState('')

  // backend connection (Vercel UI + local Python backend)
  const [backendStatus, setBackendStatus] = useState<'checking'|'online'|'offline'>('checking')
  const [apiBaseInput, setApiBaseInput] = useState(getApiBase() || 'http://localhost:8000')
  const [hosted, setHosted] = useState(false)

  const checkBackend = async () => {
    setBackendStatus('checking')
    try { await api.health(); setBackendStatus('online') }
    catch { setBackendStatus('offline') }
  }

  async function refreshTracks(selectId?: number) {
    const res = await api.tracks()
    setTracks(res.tracks)
    const id = selectId ?? selectedId ?? (res.tracks[0]?.id ?? null)
    setSelectedId(id)
    if (id) {
      const t = await api.track(id)
      setSelectedTrack(t)
    } else {
      setSelectedTrack(null)
    }
  }

  async function refreshSetlists(selectId?: number) {
    const res = await api.setlists()
    setSetlists(res.setlists)
    const id = selectId ?? activeSetlistId ?? (res.setlists[0]?.id ?? null)
    setActiveSetlistId(id)
    if (id) {
      const sl = await api.getSetlist(id)
      setActiveSetlist(sl)
    } else {
      setActiveSetlist(null)
    }
  }

  useEffect(() => {
    setHosted(!['localhost','127.0.0.1','0.0.0.0','[::1]'].includes(location.hostname))
    checkBackend()
    refreshTracks().catch(()=>{})
    refreshSetlists().catch(()=>{})
    api.settings().then(setSettings).catch(()=>{})
  }, [])

  // poll while analyzing
  useEffect(() => {
    const hasPending = tracks.some(t => t.analysis_status === 'pending')
    if (!hasPending) return
    const t = setInterval(() => { refreshTracks().catch(()=>{}); if (activeSetlistId) refreshSetlists(activeSetlistId).catch(()=>{}) }, 2500)
    return () => clearInterval(t)
  }, [tracks, activeSetlistId])

  useEffect(() => {
    const a = audioRef.current
    if (!a) return
    const onTime = () => setCurrentTime(a.currentTime)
    const onPlay = () => setIsPlaying(true)
    const onPause = () => setIsPlaying(false)
    a.addEventListener('timeupdate', onTime)
    a.addEventListener('play', onPlay)
    a.addEventListener('pause', onPause)
    return () => { a.removeEventListener('timeupdate', onTime); a.removeEventListener('play', onPlay); a.removeEventListener('pause', onPause) }
  }, [selectedTrack?.id])

  const onUpload = async (files: FileList | null) => {
    if (!files || !files.length) return
    setLoading(true); setMessage('Uploading and analyzing...')
    try {
      await api.upload(Array.from(files))
      await refreshTracks()
      setMessage('Upload complete. Analysis runs in background (refreshes automatically).')
      setPage('library')
    } catch (e:any) { setMessage('Upload failed: ' + e.message) }
    finally { setLoading(false) }
  }

  const selectTrack = async (id:number) => {
    setSelectedId(id)
    const t = await api.track(id)
    setSelectedTrack(t)
    setCurrentTime(0)
    setIsPlaying(false)
  }

  const addCueAtPlayhead = async () => {
    if (!selectedTrack) return
    const name = prompt('Cue name:', 'Custom Cue')
    if (!name) return
    await api.addCue(selectedTrack.id, { name, time: currentTime, color: '#4CC9FF', kind: 'custom' })
    await selectTrack(selectedTrack.id)
  }

  const updateCue = async (cue:Cue, patch: Partial<Cue>) => {
    await api.updateCue(cue.id, patch)
    if (selectedTrack) await selectTrack(selectedTrack.id)
  }
  const deleteCue = async (cue:Cue) => {
    await api.deleteCue(cue.id)
    if (selectedTrack) await selectTrack(selectedTrack.id)
  }

  const ensureSetlist = async () => {
    if (activeSetlistId) return activeSetlistId
    const sl = await api.createSetlist('My DeckPrep Setlist', 'auto')
    await refreshSetlists(sl.id)
    return sl.id
  }

  const addToSetlist = async (trackId:number) => {
    const sid = await ensureSetlist()
    const current = activeSetlist?.items.map(i=>i.track.id) || []
    if (current.includes(trackId)) { setPage('setlist'); return }
    await api.setSetlistItems(sid, [...current, trackId])
    await refreshSetlists(sid)
    setPage('setlist')
  }

  const moveSetlistItem = async (from:number, to:number) => {
    if (!activeSetlist) return
    const ids = activeSetlist.items.map(i=>i.track.id)
    if (from === to || from < 0 || to < 0 || from >= ids.length || to >= ids.length) return
    const [m] = ids.splice(from,1)
    ids.splice(to,0,m)
    const res = await api.setSetlistItems(activeSetlist.setlist.id, ids)
    setActiveSetlist(res)
  }

  const removeFromSetlist = async (index:number) => {
    if (!activeSetlist) return
    const ids = activeSetlist.items.map(i=>i.track.id).filter((_,i)=>i!==index)
    const res = await api.setSetlistItems(activeSetlist.setlist.id, ids)
    setActiveSetlist(res)
  }

  const generateSetlist = async () => {
    const sid = await ensureSetlist()
    setMessage('Generating setlist...')
    try {
      const res = await api.generateSetlist(sid, setlistMode)
      setActiveSetlist(res)
      setMessage('Setlist generated. You can still drag tracks to adjust.')
      setPage('setlist')
    } catch(e:any){ setMessage('Failed to generate: '+e.message) }
  }

  const perfectOrder = async () => {
    const sid = await ensureSetlist()
    setMessage('Computing the best possible order (this may take a few seconds)...')
    try {
      const result = await api.perfectOrder(sid, setlistMode, true)
      const res = await api.setSetlistItems(sid, result.track_ids)
      setActiveSetlist(res)
      setMessage(`Perfect order applied. Score: ${result.score.toFixed(3)} (evaluated ${result.evaluated} orders). Drag to fine-tune.`)
      setPage('setlist')
    } catch(e:any){ setMessage('Failed to compute perfect order: '+e.message) }
  }

  const loadTransition = async (fromId:number, toId:number) => {
    setPlanLoading(true); setPage('transition'); setAnimStep(0); setIsPlayingAnim(false); setPreviewPlaying(false)
    if (previewRef.current) { previewRef.current.pause(); previewRef.current.currentTime = 0 }
    try {
      const p = await api.transition(fromId, toId)
      setPlan(p)
    } catch(e:any) { setMessage('Could not build transition: '+e.message) }
    finally { setPlanLoading(false) }
  }

  const playPreview = async (withAnimation: boolean) => {
    if (!plan || !previewRef.current) return
    const el = previewRef.current
    try {
      el.currentTime = 0
      el.playbackRate = settings?.animationSpeed || 1
      await el.play()
      setPreviewPlaying(true)
      setAnimStep(0)
      setIsPlayingAnim(withAnimation)
    } catch(e:any) { setMessage('Audio preview failed: '+e.message) }
  }

  const stopPreview = () => {
    if (previewRef.current) { previewRef.current.pause(); previewRef.current.currentTime = 0 }
    setPreviewPlaying(false); setIsPlayingAnim(false); setAnimStep(0)
  }

  // animation playback
  useEffect(() => {
    if (!isPlayingAnim || !plan) return
    const total = plan.timeline.length
    if (animStep >= total - 1) { setIsPlayingAnim(false); return }
    const ms = 1200 / (settings?.animationSpeed || 1)
    const t = setTimeout(() => setAnimStep(s => Math.min(total-1, s+1)), ms)
    return () => clearTimeout(t)
  }, [isPlayingAnim, animStep, plan, settings])

  // Smooth playhead / deck animation for the club mix audio player
  useEffect(() => {
    if (!mixPlaying) return
    let raf = 0
    const tick = () => {
      const a = mixAudioRef.current
      if (a) setMixTime(a.currentTime)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [mixPlaying])

  const animAction = plan?.timeline[Math.min(animStep, (plan?.timeline.length||1)-1)]?.action || 'play_a'
  const crossfaderPos = animAction === 'play_a' || animAction === 'cue_b' ? 8 : animAction === 'start_b' ? 25 : animAction === 'cross_middle' ? 50 : animAction === 'bass_swap' ? 55 : animAction === 'to_b' ? 85 : 92
  const deckAPlaying = animAction !== 'done' && animAction !== 'to_b' ? true : (animAction === 'to_b' ? true : false)
  const deckBPlaying = ['start_b','cross_middle','bass_swap','to_b','done'].includes(animAction)
  const bassSwapActive = animAction === 'bass_swap'

  const renderClubMix = async (maxTracks?: number) => {
    if (!activeSetlist) return
    if (!maxTracks && activeSetlist.items.length > 12) {
      const ok = window.confirm(`This will render all ${activeSetlist.items.length} tracks as one WAV (large file, may take a while). For a quick audition use “3-deck preview (4 tracks)”. Continue?`)
      if (!ok) return
    }
    setClubMixError('')
    setClubMix(null)
    setClubMixLoading(maxTracks ? 'preview' : 'full')
    try {
      const res = await api.clubMix(activeSetlist.setlist.id, maxTracks)
      setClubMix(res)
      setMixTime(0)
      setMixPlaying(false)
      setSelectedTransitionIdx(0)
      setDemoProgress(0.5)
    } catch (e: any) {
      setClubMixError(e?.message || 'Could not render the club mix.')
    } finally {
      setClubMixLoading(null)
    }
  }

  const exportSetlist = async () => {
    if (!activeSetlist) { setExportResult('Create/select a setlist first.'); return }
    const targets = Object.entries(exportTargets).filter(([,v])=>v).map(([k])=>k)
    if (!targets.length) { setExportResult('Select at least one export target.'); return }
    const res = await api.exportSetlist(activeSetlist.setlist.id, targets)
    setExportFiles(res.files)
    setExportResult(res.files.map(f => `• ${f}`).join('\n'))
  }

  const saveSettings = async () => {
    if (!settings) return
    await api.saveSettings(settings)
    setSettingsSaved('Settings saved.')
    setTimeout(()=>setSettingsSaved(''), 2000)
  }

  const selectedIndexInSetlist = useMemo(() => activeSetlist?.items.findIndex(i => i.track.id === selectedId) ?? -1, [activeSetlist, selectedId])

  const stats = useMemo(() => {
    const done = tracks.filter(t=>t.analysis_status==='done').length
    const avgBpm = tracks.filter(t=>t.bpm).reduce((a,t)=>a+(t.bpm||0),0) / Math.max(1, tracks.filter(t=>t.bpm).length)
    return { total: tracks.length, done, avgBpm }
  }, [tracks])

  // ---- Club mix deck view state (derived from audio time) ----
  const mixTransitionEvents = clubMix ? clubMix.metadata.events.filter(e => e.event === 'transition') : []
  const mixTrackDetails = clubMix?.metadata.track_details || []
  const activeTransitionEvent = mixTransitionEvents.find(e => mixTime >= e.at && mixTime < e.at + (e.overlap_seconds || 0)) || null
  const activeTransitionIdx = activeTransitionEvent ? mixTransitionEvents.indexOf(activeTransitionEvent) : -1
  const activeBodyEvent = clubMix
    ? clubMix.metadata.events.find(e => (e.event === 'body' || e.event === 'outro') && mixTime >= e.at && mixTime < e.at + (e.seconds || 0)) || null
    : null
  const deckIdx = Math.max(0, Math.min(activeTransitionIdx >= 0 ? activeTransitionIdx : selectedTransitionIdx, Math.max(0, mixTransitionEvents.length - 1)))
  const deckEvent = mixTransitionEvents[deckIdx] || null
  const deckTr = clubMix?.metadata.transitions[deckIdx] || null
  const inDeckWindow = !!activeTransitionEvent && activeTransitionIdx === deckIdx
  const deckOverlap = deckEvent?.overlap_seconds || 1
  const deckProgress = inDeckWindow ? Math.max(0, Math.min(1, (mixTime - (deckEvent?.at || 0)) / deckOverlap)) : demoProgress
  const deckLocalT = deckProgress * deckOverlap
  const swapT = deckEvent?.swap_at ?? deckOverlap / 2
  const swapProgress = smooth01((deckLocalT - swapT * 0.35) / Math.max(0.1, swapT * 0.9))
  const fadeProgress = smooth01(deckProgress)
  const mixCrossPos = 8 + 84 * fadeProgress
  const deckALow = 1 - 0.92 * swapProgress
  const deckBLow = 0.08 + 0.92 * swapProgress
  const detailA = mixTrackDetails.find(d => (deckEvent?.from_id && d.id === deckEvent.from_id) || d.title === deckEvent?.from)
  const detailB = mixTrackDetails.find(d => (deckEvent?.to_id && d.id === deckEvent.to_id) || d.title === deckEvent?.to)
  const detailC = mixTrackDetails.find(d => deckEvent?.layer ? (deckEvent.layer.track_id ? d.id === deckEvent.layer.track_id : d.title === deckEvent.layer.track) : false)
  const trackA = detailA ? tracks.find(t => t.id === detailA.id) : undefined
  const trackB = detailB ? tracks.find(t => t.id === detailB.id) : undefined
  const trackC = detailC ? tracks.find(t => t.id === detailC.id) : undefined
  const layerActive = !!(deckEvent?.layer && deckLocalT >= (deckEvent.layer.starts_at || 0))
  const layerStartFrac = deckEvent?.layer ? Math.min(1, (deckEvent.layer.starts_at || 0) / deckOverlap) : 1
  const deckATime = (deckEvent?.a_start || 0) + deckLocalT
  const deckBTime = (deckEvent?.b_start || 0) + deckLocalT
  const deckASpinning = deckProgress < 0.98
  const deckBSpinning = deckProgress > 0.02
  const stepLabel = deckProgress < 0.12
    ? 'Cue Deck B on the downbeat with LOW bass cut, crossfader to center'
    : swapProgress < 0.95
      ? 'Bass swap: bring Deck A LOW down while opening Deck B LOW'
      : deckProgress < 0.86
        ? 'Both beats locked — let Deck B build'
        : 'Fade Deck A out — Deck B takes over'
  const playingTrackIds = new Set<number>()
  if (activeTransitionEvent) {
    if (activeTransitionEvent.from_id) playingTrackIds.add(activeTransitionEvent.from_id)
    if (activeTransitionEvent.to_id) playingTrackIds.add(activeTransitionEvent.to_id)
    if (activeTransitionEvent.layer?.track_id) playingTrackIds.add(activeTransitionEvent.layer.track_id)
  } else if (activeBodyEvent?.track_id) {
    playingTrackIds.add(activeBodyEvent.track_id)
  }

  const selectMixTransition = (idx: number) => {
    const ev = mixTransitionEvents[idx]
    if (!ev) return
    setSelectedTransitionIdx(idx)
    setDemoProgress(0.5)
    const target = ev.at
    setMixTime(target)
    const a = mixAudioRef.current
    if (a && a.readyState >= 1) {
      try { a.currentTime = target } catch { /* ignore */ }
    }
  }

  const scrubClubMix = (fraction: number) => {
    const f = Math.max(0, Math.min(1, fraction))
    setSelectedTransitionIdx(deckIdx)
    setDemoProgress(f)
    if (deckEvent) {
      const target = deckEvent.at + f * deckOverlap
      setMixTime(target)
      const a = mixAudioRef.current
      if (a && a.readyState >= 1) {
        try { a.currentTime = target } catch { /* ignore */ }
      }
    }
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          {logoSvg}
          <div>
            <h1>Deck<span>Prep</span></h1>
            <p>Plan cues. Nail transitions.</p>
          </div>
        </div>
        <nav className="nav">
          {([
            ['library','Library & Analysis'],
            ['setlist','Setlist Builder'],
            ['transition','Transition Studio'],
            ['export','Export Center'],
            ['settings','Settings'],
          ] as [Page,string][]).map(([k,label]) => (
            <button key={k} className={page===k?'active':''} onClick={()=>setPage(k)}><span className="dot"/> {label}</button>
          ))}
        </nav>
        <div className="side-footer">
          <div><strong>Local-first.</strong> Your audio stays on your machine.</div>
          <div style={{marginTop:8}}>Built from scratch • English UI</div>
        </div>
      </aside>

      <main className="main">
        <div className="topbar">
          <div>
            <h2>{({library:'Library & Analysis',setlist:'Setlist Builder',transition:'Transition Studio',export:'Export Center',settings:'Settings'} as any)[page]}</h2>
            <p>
              {page==='library' && 'Import tracks, analyze BPM/key/energy, and set cue points.'}
              {page==='setlist' && 'Auto-build an order or drag-and-drop to craft your own flow.'}
              {page==='transition' && 'See exactly how to mix two tracks with an animated DJ deck view.'}
              {page==='export' && 'Export your prep to DJ software and a printable PDF.'}
              {page==='settings' && 'Tune analysis, transitions, and display preferences.'}
            </p>
          </div>
          <div className="actions">
            <label className="btn primary" style={{cursor:'pointer'}}>
              {loading ? 'Uploading…' : 'Import audio'}
              <input type="file" multiple accept=".mp3,.wav,.flac,.aiff,.aif,.ogg,.m4a,audio/*" style={{display:'none'}} onChange={e=>onUpload(e.target.files)} />
            </label>
            <button className="btn" onClick={generateSetlist}>Auto-generate setlist</button>
            <button className="btn primary" onClick={perfectOrder}>Perfect order</button>
          </div>
        </div>

        {hosted && backendStatus !== 'online' && (
          <div className="panel" style={{marginBottom:16,borderColor:'#4CC9FF'}}>
            <div className="panel-body">
              <div style={{display:'flex',gap:12,alignItems:'flex-start',flexWrap:'wrap'}}>
                <div style={{flex:1,minWidth:280}}>
                  <strong>{backendStatus==='checking' ? 'Checking your local backend…' : 'Connect your local backend to use this page'}</strong>
                  <div className="muted" style={{fontSize:13,marginTop:6,lineHeight:1.5}}>
                    This is the free Vercel-hosted interface. Analysis and uploads run on <strong>your own computer</strong>,
                    so start DeckPrep locally once: <code>cd DeckPrep &amp;&amp; ./scripts/run-dev.sh</code>.
                    The page will then use <code>{getApiBase() || 'http://localhost:8000'}</code> automatically. No cloud account or payment needed.
                  </div>
                </div>
                <div className="actions">
                  <button className="btn" onClick={checkBackend}>Retry connection</button>
                  <a className="btn primary" href="https://github.com/oolievier/DeckPrep#local-setup" target="_blank" rel="noreferrer">Setup instructions</a>
                </div>
              </div>
            </div>
          </div>
        )}
        {hosted && backendStatus === 'online' && (
          <div className="pill good" style={{marginBottom:14}}>Connected to local backend at {getApiBase() || 'this origin'} — audio stays on your machine</div>
        )}

        {message && <div className="panel" style={{marginBottom:16}}><div className="panel-body" style={{color:'#d7e7d2'}}>{message}</div></div>}

        {page === 'library' && (
          <div className="stack">
            <div className="grid-3">
              <div className="kpi"><div className="label">Tracks in library</div><div className="value">{stats.total}</div><div className="hint">Local files, ready to prep</div></div>
              <div className="kpi"><div className="label">Analyzed</div><div className="value">{stats.done}/{stats.total}</div><div className="hint">BPM, key, energy, structure, cues</div></div>
              <div className="kpi"><div className="label">Average BPM</div><div className="value">{stats.avgBpm ? stats.avgBpm.toFixed(1) : '—'}</div><div className="hint">Based on analyzed tracks</div></div>
            </div>

            <div className="panel">
              <div className="panel-header"><div><h3>Import audio</h3><div className="sub">MP3, WAV, FLAC, AIFF, OGG, M4A. Analysis starts automatically.</div></div></div>
              <div className="panel-body">
                <div className={`dropzone ${''}`} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault(); onUpload(e.dataTransfer.files)}}>
                  <strong>Drag & drop audio files here</strong>
                  <span>or use “Import audio”. Files are analyzed locally (BPM, key, energy, cue suggestions).</span>
                </div>
              </div>
            </div>

            <div className="grid-2">
              <div className="panel">
                <div className="panel-header">
                  <div><h3>Track library</h3><div className="sub">Click a track to inspect waveform, cues, and details.</div></div>
                  <button className="btn small ghost" onClick={()=>refreshTracks()}>Refresh</button>
                </div>
                <div className="panel-body table-wrap">
                  <table>
                    <thead><tr><th>Track</th><th>BPM</th><th>Key</th><th>Energy</th><th>Duration</th><th>Status</th><th></th></tr></thead>
                    <tbody>
                      {tracks.map(t => (
                        <tr key={t.id} onClick={()=>selectTrack(t.id)} style={{cursor:'pointer', background: selectedId===t.id ? '#1f2a24' : undefined}}>
                          <td>
                            <div style={{fontWeight:700}}>{t.title || t.filename}</div>
                            <div className="muted" style={{fontSize:12}}>{t.artist || 'Unknown artist'}</div>
                          </td>
                          <td>{t.bpm ? t.bpm.toFixed(1) : '—'}</td>
                          <td>{t.camelot || '—'} <span className="muted">{t.musical_key ? `(${t.musical_key})` : ''}</span></td>
                          <td>{t.energy != null ? Number(t.energy).toFixed(2) : '—'}</td>
                          <td>{fmtTime(t.duration)}</td>
                          <td>{badgeForStatus(t.analysis_status)}</td>
                          <td><button className="btn small" onClick={(e)=>{e.stopPropagation(); addToSetlist(t.id)}}>Add to setlist</button></td>
                        </tr>
                      ))}
                      {!tracks.length && <tr><td colSpan={7} className="muted">No tracks yet. Import some audio to get started.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="panel">
                <div className="panel-header">
                  <div><h3>Track detail & cues</h3><div className="sub">Waveform, suggested cues, and quick edits.</div></div>
                  {selectedTrack && <button className="btn small" onClick={()=>api.analyze(selectedTrack.id).then(()=>refreshTracks(selectedTrack.id))}>Re-analyze</button>}
                </div>
                <div className="panel-body">
                  {!selectedTrack && <div className="muted">Select a track to see details.</div>}
                  {selectedTrack && (
                    <div className="stack" style={{gap:12}}>
                      <div>
                        <div style={{fontWeight:800, fontSize:20}}>{selectedTrack.title || selectedTrack.filename}</div>
                        <div className="muted">{selectedTrack.artist || 'Unknown artist'} {selectedTrack.album ? `• ${selectedTrack.album}` : ''}</div>
                      </div>
                      <Waveform waveform={selectedTrack.waveform} duration={selectedTrack.duration} cues={selectedTrack.cues} currentTime={currentTime} onSeek={(t)=>{ if(audioRef.current){audioRef.current.currentTime=t; setCurrentTime(t)} }} />
                      <div style={{display:'flex', gap:8, alignItems:'center', flexWrap:'wrap'}}>
                        <audio ref={audioRef} src={api.audioUrl(selectedTrack.id)} preload="metadata" style={{width:'100%'}} controls onLoadedMetadata={(e)=>{ /* */ }} />
                        <button className="btn small" onClick={addCueAtPlayhead}>+ Add cue at playhead ({fmtTime(currentTime)})</button>
                        <button className="btn small ghost" onClick={()=>addToSetlist(selectedTrack.id)}>Add to setlist</button>
                        {selectedIndexInSetlist >= 0 && activeSetlist && selectedIndexInSetlist < activeSetlist.items.length-1 && (
                          <button className="btn small" onClick={()=>loadTransition(activeSetlist.items[selectedIndexInSetlist].track.id, activeSetlist.items[selectedIndexInSetlist+1].track.id)}>Show transition to next</button>
                        )}
                      </div>

                      <div className="track-meta">
                        <div className="meta-box"><div className="label">BPM</div><div className="val">{selectedTrack.bpm?.toFixed(1) || '—'}</div><div className="muted" style={{fontSize:11}}>confidence {Math.round((selectedTrack.bpm_confidence||0)*100)}%</div></div>
                        <div className="meta-box"><div className="label">Key / Camelot</div><div className="val">{selectedTrack.camelot || '—'}</div><div className="muted" style={{fontSize:11}}>{selectedTrack.musical_key || 'Unknown'}</div></div>
                        <div className="meta-box"><div className="label">Energy</div><div className="val">{selectedTrack.energy != null ? Number(selectedTrack.energy).toFixed(2) : '—'}</div><div className="muted" style={{fontSize:11}}>0.0 calm → 1.0 intense</div></div>
                        <div className="meta-box"><div className="label">Duration</div><div className="val">{fmtTime(selectedTrack.duration)}</div><div className="muted" style={{fontSize:11}}>{selectedTrack.cue_count || selectedTrack.cues?.length || 0} cue points</div></div>
                      </div>

                      <div>
                        <div style={{fontWeight:700, marginBottom:8}}>Cue points (suggested + editable)</div>
                        <div className="cue-list">
                          {(selectedTrack.cues||[]).map(cue => (
                            <div className="cue-row" key={cue.id}>
                              <span className="cue-dot" style={{background:cue.color}} />
                              <input value={cue.name} onChange={e=>updateCue(cue,{name:e.target.value})} />
                              <input value={fmtTime(cue.time)} onChange={e=>{
                                const v=e.target.value.trim(); const m=v.match(/^(\d+):(\d{1,2})$/); if(m){ updateCue(cue,{time: parseInt(m[1])*60+parseInt(m[2])}) }
                              }} />
                              <select value={cue.kind} onChange={e=>updateCue(cue,{kind:e.target.value})} style={{background:'#0f141a',border:'1px solid #344153',color:'var(--text)',padding:'6px 8px',borderRadius:6}}>
                                <option value="load">load</option>
                                <option value="mix_in">mix in</option>
                                <option value="peak">peak</option>
                                <option value="mix_out">mix out</option>
                                <option value="custom">custom</option>
                              </select>
                              <button className="btn small danger" onClick={()=>deleteCue(cue)}>Delete</button>
                            </div>
                          ))}
                          {(!selectedTrack.cues || selectedTrack.cues.length===0) && <div className="muted">No cues yet. Add one at the playhead or re-analyze.</div>}
                        </div>
                        <div className="muted" style={{fontSize:12, marginTop:8}}>Tip: put “Mix In” near the end of the intro and “Mix Out” at the outro start for smooth blends.</div>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {page === 'setlist' && (
          <div className="stack">
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3>Club mix renderer <span className="pill info">multi-deck</span></h3>
                  <div className="sub">Renders the setlist as one continuous WAV: all decks locked to one beatgrid, phrase-long blends, bass swaps, EQ filter sweeps and 3-deck layering.</div>
                </div>
                <div className="actions">
                  <button className="btn primary" disabled={!activeSetlist?.items?.length || !!clubMixLoading} onClick={()=>renderClubMix(4)}>
                    {clubMixLoading==='preview' ? 'Rendering preview…' : '3-deck preview (first 4)'}
                  </button>
                  <button className="btn" disabled={!activeSetlist?.items?.length || !!clubMixLoading} onClick={()=>renderClubMix()}>
                    {clubMixLoading==='full' ? `Rendering all ${activeSetlist?.items?.length || ''} tracks…` : 'Generate full list + mix'}
                  </button>
                </div>
              </div>
              <div className="panel-body">
                {clubMixLoading && <div className="pill info">Analyzing, time-stretching and mixing… this can take a moment for long sets.</div>}
                {clubMixError && <div className="pill warn">{clubMixError}</div>}
                {!clubMix && !clubMixLoading && !clubMixError && (
                  <div className="muted">Choose “3-deck preview” to hear the first 3–4 tracks flow, or “Generate full list + mix” to build the complete track list, every transition and one continuous WAV. The WAV stays on your machine.</div>
                )}
                {clubMix && (
                  <div className="stack" style={{gap:14}}>
                    <div className="actions" style={{alignItems:'center', flexWrap:'wrap'}}>
                      <audio ref={mixAudioRef} controls src={apiUrl(clubMix.url)} style={{minWidth:320}} preload="metadata"
                        onPlay={()=>setMixPlaying(true)}
                        onPause={()=>setMixPlaying(false)}
                        onEnded={()=>setMixPlaying(false)}
                        onTimeUpdate={e=>setMixTime(e.currentTarget.currentTime)} />
                      <a className="btn primary" href={apiUrl(clubMix.url)} download>Download WAV</a>
                      <span className="pill info" style={{whiteSpace:'normal'}}>
                        {activeTransitionEvent
                          ? <>Now mixing: <strong>{detailA?.title || activeTransitionEvent.from}</strong> + <strong>{detailB?.title || activeTransitionEvent.to}</strong>{activeTransitionEvent.layer && layerActive ? <> + <strong>{detailC?.title || activeTransitionEvent.layer.track}</strong></> : null}</>
                          : activeBodyEvent
                            ? <>Now playing: <strong>{mixTrackDetails.find(d=>d.id===activeBodyEvent.track_id)?.title || activeBodyEvent.track}</strong></>
                            : 'Press play, or pick a transition below'}
                      </span>
                    </div>

                    <div className="deck-grid" style={{gridTemplateColumns:'repeat(4,1fr)'}}>
                      <div className="kpi"><div className="label">Master tempo</div><div className="value">{clubMix.metadata.master_bpm.toFixed(1)}</div><div className="hint">BPM — every deck locked to this grid</div></div>
                      <div className="kpi"><div className="label">Mix length</div><div className="value">{fmtTime(clubMix.metadata.duration_seconds)}</div><div className="hint">{clubMix.metadata.tracks.length} tracks</div></div>
                      <div className="kpi"><div className="label">Transitions</div><div className="value">{clubMix.metadata.transitions.length}</div><div className="hint">phrase blends with bass swap</div></div>
                      <div className="kpi"><div className="label">3-deck layers</div><div className="value">{clubMix.metadata.three_deck_layers}</div><div className="hint">moments where 3 tracks overlap</div></div>
                    </div>

                    <div>
                      <div className="muted" style={{fontSize:12, marginBottom:6}}>Pick a transition to see exactly what to do on the decks. Click one to jump the audio there, then press play or scrub the transition below.</div>
                      <div className="actions" style={{flexWrap:'wrap'}}>
                        {mixTransitionEvents.map((ev, i) => {
                          const tr = clubMix.metadata.transitions[i]
                          return (
                            <button key={i} className={`btn small ${i===deckIdx ? 'primary' : ''}`} onClick={()=>selectMixTransition(i)}>
                              {i+1}. {(tr?.from || ev.from || '').slice(0,22)} → {(tr?.to || ev.to || '').slice(0,22)}
                            </button>
                          )
                        })}
                      </div>
                    </div>

                    {deckEvent && deckTr && (
                      <div className="panel" style={{background:'#10151c'}}>
                        <div className="panel-body stack" style={{gap:12}}>
                          <div className="muted" style={{display:'flex',justifyContent:'space-between',gap:10,flexWrap:'wrap'}}>
                            <span><strong style={{color:'var(--text)'}}>Transition {deckIdx+1}: {deckTr.from} → {deckTr.to}</strong> • {deckTr.bars} bars (~{Math.round(deckEvent.overlap_seconds||0)}s) • {deckTr.key_label}</span>
                            <span>Master {clubMix.metadata.master_bpm.toFixed(1)} BPM</span>
                          </div>

                          <div className="deck-grid">
                            {/* Deck A */}
                            <div className="deck a">
                              <h4>DECK A — OUTGOING</h4>
                              <div className="trackname">{detailA?.title || deckEvent.from}<br/><span className="muted" style={{fontSize:13}}>{(detailA?.bpm ?? 0).toFixed(1)} BPM • {detailA?.camelot || '—'} • pitch {(detailA?.pitch_percent ?? 0) >= 0 ? '+' : ''}{(detailA?.pitch_percent ?? 0).toFixed(1)}%</span></div>
                              <div className="platter-wrap">
                                <div className={`platter ${deckASpinning?'playing':''}`} style={{opacity: 0.45 + 0.55*(1-fadeProgress)}}>
                                  <div className="platter-mark" /><div className="spindle" />
                                </div>
                                <div className="deck-wave">
                                  <div className="muted" style={{fontSize:11,marginBottom:5}}>TRANSITION WINDOW — MIX-OUT STARTS {fmtTime(deckEvent.a_start || 0)}</div>
                                  <div className="mini-wave">
                                    <div className="window" style={{
                                      left: `${Math.max(0, Math.min(100, ((deckEvent.a_start||0)/Math.max(1, detailA?.duration||1))*100))}%`,
                                      width: `${Math.max(1, Math.min(100, (deckOverlap/Math.max(1, detailA?.duration||1))*100))}%`
                                    }} />
                                    <Waveform waveform={trackA?.waveform || []} duration={detailA?.duration || 100} currentTime={deckATime} height={70} />
                                  </div>
                                  <div className="muted" style={{fontSize:12,marginTop:6}}>Audible {Math.round((1-fadeProgress)*100)}% • LOW {Math.round(deckALow*100)}%</div>
                                </div>
                              </div>
                              <div className="deck-readout">
                                <div className="readout"><div className="k">BPM</div><div className="v">{(detailA?.bpm ?? 0).toFixed(1)}</div></div>
                                <div className="readout"><div className="k">Key</div><div className="v">{detailA?.camelot || '—'}</div></div>
                                <div className="readout"><div className="k">Action</div><div className="v" style={{fontSize:12}}>{deckProgress>0.985?'FADED OUT':(swapProgress>0.1&&swapProgress<0.95)?'LOW EQ DOWN':'PLAYING'}</div></div>
                              </div>
                            </div>

                            {/* Mixer */}
                            <div className="mixer">
                              <h4>MIXER</h4>
                              <div className="crossfader">
                                <div className="label">CROSSFADER — {mixCrossPos<40?'DECK A':mixCrossPos>60?'DECK B':'CENTER'}</div>
                                <div className="fader-track"><div className="fader-knob" style={{left:`${mixCrossPos}%`, transition:'left .08s linear'}} /></div>
                                <div className="fader-marks"><span>A</span><span>CENTER</span><span>B</span></div>
                              </div>
                              <div className="eq">
                                <div className="eq-col"><h5>DECK A EQ</h5><div className="knob-row">{['HI','MID','LOW'].map(k=><div key={k} className={`knob ${k==='LOW' && swapProgress>0.1 && swapProgress<0.95 ?'active':''}`}><div className="knob-dial"/><span>{k}{k==='LOW'?` ${Math.round(deckALow*100)}%`:''}</span></div>)}</div></div>
                                <div className="eq-col"><h5>DECK B EQ</h5><div className="knob-row">{['HI','MID','LOW'].map(k=><div key={k} className={`knob ${k==='LOW' && swapProgress>0.1 && swapProgress<0.95 ?'active':''}`}><div className="knob-dial"/><span>{k}{k==='LOW'?` ${Math.round(deckBLow*100)}%`:''}</span></div>)}</div></div>
                              </div>
                              <div>
                                <div className="label muted" style={{fontSize:11,marginBottom:5}}>BASS SWAP {Math.round(swapProgress*100)}%</div>
                                <div className="meter"><div style={{width:`${Math.round(swapProgress*100)}%`}} /></div>
                              </div>
                              <div className="crossfader" style={{textAlign:'center'}}>
                                <div className="label" style={{marginBottom:4}}>NOW DO THIS</div>
                                <div style={{fontSize:13,fontWeight:800,color:'var(--accent)'}}>{stepLabel}</div>
                                <div className="muted" style={{fontSize:11,marginTop:5}}>{deckTr.bars} bars • {deckTr.key_label} • {Math.round(deckProgress*100)}%</div>
                              </div>
                            </div>

                            {/* Deck B */}
                            <div className="deck b">
                              <h4>DECK B — INCOMING</h4>
                              <div className="trackname">{detailB?.title || deckEvent.to}<br/><span className="muted" style={{fontSize:13}}>{(detailB?.bpm ?? 0).toFixed(1)} BPM • {detailB?.camelot || '—'} • pitch {(detailB?.pitch_percent ?? 0) >= 0 ? '+' : ''}{(detailB?.pitch_percent ?? 0).toFixed(1)}%</span></div>
                              <div className="platter-wrap">
                                <div className={`platter ${deckBSpinning?'playing':''}`} style={{opacity: 0.45 + 0.55*fadeProgress}}>
                                  <div className="platter-mark" /><div className="spindle" />
                                </div>
                                <div className="deck-wave">
                                  <div className="muted" style={{fontSize:11,marginBottom:5}}>TRANSITION WINDOW — MIX-IN STARTS {fmtTime(deckEvent.b_start || 0)}</div>
                                  <div className="mini-wave">
                                    <div className="window" style={{
                                      left: `${Math.max(0, Math.min(100, ((deckEvent.b_start||0)/Math.max(1, detailB?.duration||1))*100))}%`,
                                      width: `${Math.max(1, Math.min(100, (deckOverlap/Math.max(1, detailB?.duration||1))*100))}%`
                                    }} />
                                    <Waveform waveform={trackB?.waveform || []} duration={detailB?.duration || 100} currentTime={deckBTime} height={70} />
                                  </div>
                                  <div className="muted" style={{fontSize:12,marginTop:6}}>Audible {Math.round(fadeProgress*100)}% • LOW {Math.round(deckBLow*100)}%</div>
                                </div>
                              </div>
                              <div className="deck-readout">
                                <div className="readout"><div className="k">BPM</div><div className="v">{(detailB?.bpm ?? 0).toFixed(1)}</div></div>
                                <div className="readout"><div className="k">Key</div><div className="v">{detailB?.camelot || '—'}</div></div>
                                <div className="readout"><div className="k">Action</div><div className="v" style={{fontSize:12}}>{(swapProgress>0.1&&swapProgress<0.95)?'LOW EQ UP':fadeProgress>0.02?'PLAYING':'CUED'}</div></div>
                              </div>
                            </div>
                          </div>

                          {deckEvent.layer && (
                            <div className="deck" style={{borderColor: layerActive ? 'var(--accent2)' : '#2e3948', opacity: layerActive ? 1 : 0.65}}>
                              <h4>DECK C — 3-DECK LAYER {layerActive ? '• PLAYING' : '• STANDBY'}</h4>
                              <div className="trackname">{detailC?.title || deckEvent.layer.track}<br/><span className="muted" style={{fontSize:13}}>{(detailC?.bpm ?? 0).toFixed(1)} BPM • {detailC?.camelot || '—'} • enters {deckEvent.layer.bars} bars before the blend ends (at {fmtTime((deckEvent.at || 0) + (deckEvent.layer.starts_at || 0))})</span></div>
                              <div className="platter-wrap">
                                <div className={`platter ${layerActive?'playing':''}`} style={{opacity: layerActive?1:0.4}}>
                                  <div className="platter-mark" /><div className="spindle" />
                                </div>
                                <div className="deck-wave">
                                  <div className="muted" style={{fontSize:11,marginBottom:5}}>LAYER — LOW CUT, ~1.6 kHz FILTER</div>
                                  <div className="mini-wave">
                                    <div className="window" style={{left:`${layerStartFrac*100}%`, width:`${Math.max(1,(1-layerStartFrac)*100)}%`}} />
                                    <Waveform waveform={trackC?.waveform || []} duration={detailC?.duration || 100} currentTime={layerActive ? Math.max(0, deckLocalT - (deckEvent.layer.starts_at||0)) : 0} height={70} />
                                  </div>
                                  <div className="muted" style={{fontSize:12,marginTop:6}}>Let it ride quietly under A+B without bass, then it becomes the next main deck.</div>
                                </div>
                              </div>
                            </div>
                          )}

                          <div className="actions" style={{alignItems:'center'}}>
                            <span className="muted" style={{fontSize:12}}>Scrub transition</span>
                            <input type="range" min={0} max={100} value={Math.round(deckProgress*100)} onChange={e=>scrubClubMix(Number(e.target.value)/100)} style={{flex:1,minWidth:180}} />
                            <span className="pill info">{Math.round(deckProgress*100)}%</span>
                          </div>
                        </div>
                      </div>
                    )}

                    <div className="panel" style={{background:'#10151c'}}>
                      <div className="panel-body">
                        <div style={{display:'flex',justifyContent:'space-between',gap:10,flexWrap:'wrap',marginBottom:8}}>
                          <strong>Full track list ({mixTrackDetails.length} tracks)</strong>
                          <span className="muted" style={{fontSize:12}}>Generated order + BPM/key/pitch used in this mix</span>
                        </div>
                        <div className="table-wrap">
                          <table>
                            <thead><tr><th>#</th><th>Track</th><th>BPM</th><th>Key</th><th>Pitch</th><th>Status</th></tr></thead>
                            <tbody>
                              {mixTrackDetails.map((d) => {
                                const active = playingTrackIds.has(d.id)
                                const isLayer = deckEvent?.layer?.track_id === d.id && layerActive
                                return (
                                  <tr key={`${d.id}-${d.index}`} style={active ? {background:'rgba(124,255,107,.08)'} : undefined}>
                                    <td>{d.index}</td>
                                    <td>{d.title}</td>
                                    <td>{d.bpm.toFixed(1)}</td>
                                    <td>{d.camelot || '—'}</td>
                                    <td>{d.pitch_percent >= 0 ? '+' : ''}{d.pitch_percent.toFixed(1)}%</td>
                                    <td>{isLayer ? <span className="pill info">3-deck layer</span> : active ? <span className="pill good">playing</span> : <span className="muted">queued</span>}</td>
                                  </tr>
                                )
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </div>

                    <div className="stack" style={{gap:6}}>
                      <strong style={{fontSize:13}}>All transitions ({clubMix.metadata.transitions.length})</strong>
                      {clubMix.metadata.transitions.map((tr, i) => {
                        const ev = mixTransitionEvents[i]
                        const layer = ev?.layer
                        return (
                          <div key={i} className="transition-row" style={{marginLeft:0, cursor:'pointer', borderColor: i===deckIdx?'var(--accent)':undefined}} onClick={()=>selectMixTransition(i)}>
                            <div>
                              <strong>{i+1}. {tr.from} → {tr.to}</strong>{' '}
                              <span className="pill info">{tr.bars} bars</span>{' '}
                              <span className={`score-badge ${tr.key_score >= 0.7 ? 'score-great' : tr.key_score >= 0.45 ? 'score-ok' : 'score-risky'}`}>{tr.key_label}</span>
                              <span className="why"> — {tr.notes.join(' • ')}</span>
                              {layer && <div className="muted" style={{fontSize:12}}>3-deck layer: <strong>{layer.track}</strong> enters {layer.bars} bars before the blend ends.</div>}
                            </div>
                            <span className="muted" style={{fontSize:11,whiteSpace:'nowrap'}}>{ev ? fmtTime(ev.at) : ''}</span>
                          </div>
                        )
                      })}
                    </div>

                    {!!clubMix.metadata.warnings.length && (
                      <div className="muted" style={{fontSize:12}}>
                        {clubMix.metadata.warnings.slice(0, 8).map((w, i) => <div key={i}>• {w}</div>)}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3>Setlist builder</h3>
                  <div className="sub">Auto-generate by energy curve, then drag to fine-tune. Scores show mix compatibility.</div>
                </div>
                <div className="actions">
                  <select className="btn" value={setlistMode} onChange={e=>setSetlistMode(e.target.value)}>
                    <option value="warmup_peak_cooldown">Warm-up → Peak → Cooldown</option>
                    <option value="peak_only">Build to peak</option>
                    <option value="steady">Steady energy</option>
                  </select>
                  <button className="btn primary" onClick={generateSetlist}>Generate / Re-generate</button>
                  <button className="btn primary" onClick={perfectOrder} style={{background:'linear-gradient(180deg,#8dffd5,#4cc9ff)',borderColor:'#4cc9ff'}}>Perfect order (deep optimize)</button>
                  <button className="btn" onClick={async()=>{ const sl = await api.createSetlist('New Setlist', 'auto'); await refreshSetlists(sl.id) }}>New setlist</button>
                </div>
              </div>
              <div className="panel-body">
                {!activeSetlist && <div className="muted">No setlist yet. Click “Generate / Re-generate”.</div>}
                {activeSetlist && (
                  <div className="stack" style={{gap:10}}>
                    <div className="muted">Setlist: <strong style={{color:'var(--text)'}}>{activeSetlist.setlist.name}</strong> • {activeSetlist.items.length} tracks • drag rows to reorder (fast changes during prep/live).</div>
                    <div className="setlist">
                      {activeSetlist.items.map((item, idx) => (
                        <div key={item.item_id}>
                          <div className={`setlist-item ${dragIndex===idx?'dragging':''}`}
                               draggable
                               onDragStart={()=>setDragIndex(idx)}
                               onDragOver={(e)=>e.preventDefault()}
                               onDrop={async()=>{ if(dragIndex!==null){ await moveSetlistItem(dragIndex, idx); setDragIndex(null) } }}
                          >
                            <div style={{display:'flex',alignItems:'center',gap:8}}>
                              <span className="handle" title="Drag to reorder">⋮⋮</span>
                              <span className="pos">{idx+1}</span>
                            </div>
                            <div>
                              <div style={{fontWeight:700}}>{item.track.title || item.track.filename}</div>
                              <div className="muted" style={{fontSize:12}}>{item.track.artist || 'Unknown artist'}</div>
                            </div>
                            <div><span className="muted">BPM</span> <strong>{item.track.bpm?.toFixed(1) || '—'}</strong></div>
                            <div><span className="muted">Key</span> <strong>{item.track.camelot || '—'}</strong> <span className="muted" style={{fontSize:11}}>{item.track.musical_key || ''}</span></div>
                            <div><span className="muted">Energy</span> <strong>{item.track.energy != null ? Number(item.track.energy).toFixed(2) : '—'}</strong></div>
                            <div className="actions">
                              <button className="btn small ghost" onClick={()=>selectTrack(item.track.id).then(()=>setPage('library'))}>Cues</button>
                              <button className="btn small danger" onClick={()=>removeFromSetlist(idx)}>Remove</button>
                            </div>
                          </div>
                          {idx < activeSetlist.items.length - 1 && (
                            <div className="transition-row">
                              <div>
                                <strong>Transition {idx+1} → {idx+2}:</strong>{' '}
                                <span className={`score-badge ${scoreClass(item.transition_to_next?.label)}`}>{item.transition_to_next?.label || 'n/a'} ({item.transition_to_next?.score?.toFixed(2) ?? '—'})</span>
                                <span className="why"> — {(item.transition_to_next?.reasons||[]).slice(0,2).join(' • ')}</span>
                              </div>
                              <button className="btn small" onClick={()=>loadTransition(item.track.id, activeSetlist.items[idx+1].track.id)}>Open transition</button>
                            </div>
                          )}
                        </div>
                      ))}
                      {!activeSetlist.items.length && <div className="muted">This setlist is empty. Add tracks from the Library or generate automatically.</div>}
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="panel">
              <div className="panel-header"><div><h3>All tracks (quick add)</h3><div className="sub">Add tracks to the setlist and reorder by dragging above.</div></div></div>
              <div className="panel-body table-wrap">
                <table>
                  <thead><tr><th>Track</th><th>BPM</th><th>Key</th><th>Energy</th><th></th></tr></thead>
                  <tbody>
                    {tracks.map(t => (
                      <tr key={t.id}>
                        <td>{t.title || t.filename} <span className="muted" style={{fontSize:12}}>{t.artist ? `• ${t.artist}`:''}</span></td>
                        <td>{t.bpm?.toFixed(1) || '—'}</td>
                        <td>{t.camelot || '—'}</td>
                        <td>{t.energy != null ? Number(t.energy).toFixed(2) : '—'}</td>
                        <td><button className="btn small" onClick={()=>addToSetlist(t.id)}>Add</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {page === 'transition' && (
          <div className="stack">
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3>Pick a transition</h3>
                  <div className="sub">Choose two tracks from your setlist, or jump from a setlist row using “Open transition”.</div>
                </div>
              </div>
              <div className="panel-body">
                {planLoading ? <div className="muted">Building transition plan…</div> : (
                  <div className="actions">
                    {(activeSetlist?.items||[]).slice(0,-1).map((item,idx) => (
                      <button key={idx} className="btn small" onClick={()=>loadTransition(item.track.id, activeSetlist!.items[idx+1].track.id)}>
                        {idx+1}. {(item.track.title||item.track.filename).slice(0,22)} → {(activeSetlist!.items[idx+1].track.title||activeSetlist!.items[idx+1].track.filename).slice(0,22)}
                      </button>
                    ))}
                    {!activeSetlist?.items?.length && <div className="muted">Add tracks to a setlist first.</div>}
                  </div>
                )}
              </div>
            </div>

            {plan && (
              <div className="stack">
                <div className="panel">
                  <div className="panel-header">
                    <div>
                      <h3>{plan.from_track.artist || ''} {plan.from_track.title || 'Track A'} → {plan.to_track.artist || ''} {plan.to_track.title || 'Track B'}</h3>
                      <div className="sub">{plan.text_summary} • Technique: <strong style={{color:'var(--accent)'}}>{plan.technique}</strong></div>
                    </div>
                    <div className="actions">
                      <span className={`pill ${plan.score.label==='great'?'good':plan.score.label==='ok'?'warn':'bad'}`}>{plan.score.label} • {plan.score.score.toFixed(2)}</span>
                      <button className="btn primary" onClick={()=>playPreview(true)}>▶ Listen + watch transition</button>
                      <button className="btn" onClick={()=>playPreview(false)}>▶ Listen only</button>
                      <button className="btn small" onClick={stopPreview}>Stop</button>
                    </div>
                  </div>
                  <div className="panel-body">
                    <audio ref={previewRef} src={api.transitionPreviewUrl(plan.from_track.id, plan.to_track.id)} preload="none"
                      style={{width:'100%', marginBottom:12}}
                      onEnded={()=>{ setPreviewPlaying(false); setIsPlayingAnim(false); setAnimStep(0) }} />
                    {previewPlaying && <div className="pill info" style={{marginBottom:10}}>Playing audible transition preview — follow the highlighted controls.</div>}
                    {plan.beat_alignment && (
                      <div className={`pill ${plan.points.beat_aligned ? 'good' : 'warn'}`} style={{marginBottom:10}}>
                        Beat lock {plan.points.beat_aligned ? 'ON' : 'partial'} • B pitched {plan.beat_alignment.pitch_percent >= 0 ? '+' : ''}{plan.beat_alignment.pitch_percent.toFixed(1)}% to {plan.beat_alignment.target_bpm.toFixed(1)} BPM • cue snap {plan.points.phase_error_ms?.toFixed(0) ?? '?'} ms
                      </div>
                    )}
                    <div className="deck-grid">
                      {/* Deck A */}
                      <div className="deck a">
                        <h4>DECK A — OUTGOING</h4>
                        <div className="trackname">{plan.from_track.title || 'Track A'}<br/><span className="muted" style={{fontSize:13}}>{plan.from_track.artist || ''}</span></div>
                        <div className="platter-wrap">
                          <div className={`platter ${deckAPlaying?'playing':''}`}>
                            <div className="platter-mark" />
                            <div className="spindle" />
                          </div>
                          <div className="deck-wave">
                            <div className="muted" style={{fontSize:11,marginBottom:5}}>OUTRO / MIX-OUT WINDOW</div>
                            <div className="mini-wave">
                              <div className="window" style={{
                                left: `${Math.max(0,(plan.points.a_window_start/(plan.from_track.duration||1))*100)}%`,
                                width: `${Math.max(1,((plan.points.a_window_end-plan.points.a_window_start)/(plan.from_track.duration||1))*100)}%`
                              }} />
                              <Waveform waveform={[]} duration={plan.from_track.duration} height={70} />
                            </div>
                            <div className="muted" style={{fontSize:12,marginTop:6}}>Mix out at <strong style={{color:'var(--text)'}}>{fmtTime(plan.points.a_mix_out)}</strong> • fade out by {fmtTime(plan.points.a_window_end)}</div>
                          </div>
                        </div>
                        <div className="deck-readout">
                          <div className="readout"><div className="k">BPM</div><div className="v">{Number(plan.from_track.bpm||0).toFixed(1)}</div></div>
                          <div className="readout"><div className="k">Key</div><div className="v">{plan.from_track.camelot || '—'}</div></div>
                          <div className="readout"><div className="k">Action</div><div className="v" style={{fontSize:12}}>{animAction==='bass_swap'?'LOW EQ DOWN':deckAPlaying?'PLAYING':'FADED'}</div></div>
                        </div>
                      </div>

                      {/* Mixer */}
                      <div className="mixer">
                        <h4>MIXER</h4>
                        <div className="crossfader">
                          <div className="label">CROSSFADER — {crossfaderPos<40?'DECK A':crossfaderPos>60?'DECK B':'CENTER'}</div>
                          <div className="fader-track"><div className="fader-knob" style={{left:`${crossfaderPos}%`}} /></div>
                          <div className="fader-marks"><span>A</span><span>CENTER</span><span>B</span></div>
                        </div>
                        <div className="eq">
                          <div className="eq-col"><h5>DECK A EQ</h5><div className="knob-row">{['HI','MID','LOW'].map(k=><div key={k} className={`knob ${bassSwapActive && k==='LOW'?'active':''}`}><div className="knob-dial"/><span>{k}</span></div>)}</div></div>
                          <div className="eq-col"><h5>DECK B EQ</h5><div className="knob-row">{['HI','MID','LOW'].map(k=><div key={k} className={`knob ${bassSwapActive && k==='LOW'?'active':''}`}><div className="knob-dial"/><span>{k}</span></div>)}</div></div>
                        </div>
                        <div>
                          <div className="label muted" style={{fontSize:11,marginBottom:5}}>MASTER</div>
                          <div className="meter"><div style={{width:'78%'}} /></div>
                        </div>
                        <div className="crossfader" style={{textAlign:'center'}}>
                          <div className="label" style={{marginBottom:4}}>NOW DO THIS</div>
                          <div style={{fontSize:13,fontWeight:800,color:'var(--accent)'}}>{plan.timeline[Math.min(animStep,plan.timeline.length-1)]?.label}</div>
                          <div className="muted" style={{fontSize:11,marginTop:5}}>Step {animStep+1}/{plan.timeline.length}</div>
                        </div>
                      </div>

                      {/* Deck B */}
                      <div className="deck b">
                        <h4>DECK B — INCOMING</h4>
                        <div className="trackname">{plan.to_track.title || 'Track B'}<br/><span className="muted" style={{fontSize:13}}>{plan.to_track.artist || ''}</span></div>
                        <div className="platter-wrap">
                          <div className={`platter ${deckBPlaying?'playing':''}`}>
                            <div className="platter-mark" />
                            <div className="spindle" />
                          </div>
                          <div className="deck-wave">
                            <div className="muted" style={{fontSize:11,marginBottom:5}}>INTRO / MIX-IN WINDOW</div>
                            <div className="mini-wave">
                              <div className="window" style={{
                                left: `${Math.max(0,(plan.points.b_window_start/(plan.to_track.duration||1))*100)}%`,
                                width: `${Math.max(1,((plan.points.b_window_end-plan.points.b_window_start)/(plan.to_track.duration||1))*100)}%`
                              }} />
                              <Waveform waveform={[]} duration={plan.to_track.duration} height={70} />
                            </div>
                            <div className="muted" style={{fontSize:12,marginTop:6}}>Mix in at <strong style={{color:'var(--accent2)'}}>{fmtTime(plan.points.b_mix_in)}</strong> • start on downbeat</div>
                          </div>
                        </div>
                        <div className="deck-readout">
                          <div className="readout"><div className="k">BPM</div><div className="v">{Number(plan.to_track.bpm||0).toFixed(1)}</div></div>
                          <div className="readout"><div className="k">Key</div><div className="v">{plan.to_track.camelot || '—'}</div></div>
                          <div className="readout"><div className="k">Action</div><div className="v" style={{fontSize:12}}>{bassSwapActive?'LOW EQ UP':deckBPlaying?'PLAYING':'CUED'}</div></div>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                <div className="grid-2">
                  <div className="panel">
                    <div className="panel-header"><div><h3>Step-by-step — what to do</h3><div className="sub">Beginner-friendly instructions. Click “Play animation” to follow along.</div></div></div>
                    <div className="panel-body">
                      <div className="steps">
                        {plan.steps.map((s,i)=>{
                          const active = i === Math.min(animStep, Math.max(0, plan.steps.length-2))
                          return (
                            <div key={i} className={`step ${active?'active':''}`} onClick={()=>{setAnimStep(i); setIsPlayingAnim(false)}} style={{cursor:'pointer'}}>
                              <div className="when">{s.at}</div>
                              <div className="action">{s.action}</div>
                              <div className="detail">{s.detail}</div>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  </div>
                  <div className="panel">
                    <div className="panel-header"><div><h3>Why this works & warnings</h3><div className="sub">Compatibility breakdown for this transition.</div></div></div>
                    <div className="panel-body stack" style={{gap:10}}>
                      <div className="track-meta" style={{gridTemplateColumns:'repeat(2,1fr)'}}>
                        <div className="meta-box"><div className="label">BPM match</div><div className="val">{plan.score.bpm.toFixed(2)}</div></div>
                        <div className="meta-box"><div className="label">Key harmony</div><div className="val">{plan.score.key.toFixed(2)}</div></div>
                        <div className="meta-box"><div className="label">Energy flow</div><div className="val">{plan.score.energy.toFixed(2)}</div></div>
                        <div className="meta-box"><div className="label">Overall</div><div className="val">{plan.score.score.toFixed(2)}</div></div>
                      </div>
                      <div className="log">{plan.score.reasons.join('\n')}</div>
                      <div className="warnings">
                        {(plan.warnings.length ? plan.warnings : ['No major warnings. The phrase-aligned bass swap should keep this clean.']).map((w,i)=><div key={i} className="warning">⚠ {w}</div>)}
                      </div>
                      <div className="muted" style={{fontSize:12}}>Beginner tip: always swap the BASS (LOW EQ) under control. If both basslines overlap, the mix sounds muddy.</div>
                    </div>
                  </div>
                </div>
              </div>
            )}
            {!plan && !planLoading && <div className="panel"><div className="panel-body muted">Select a transition from your setlist to see the animated deck.</div></div>}
          </div>
        )}

        {page === 'export' && (
          <div className="stack">
            <div className="panel">
              <div className="panel-header"><div><h3>Export center</h3><div className="sub">Check what you want. Export is opt-in: nothing is written until you click Export.</div></div></div>
              <div className="panel-body">
                {!activeSetlist && <div className="muted">Create or select a setlist first.</div>}
                {activeSetlist && (
                  <div className="stack">
                    <div className="muted">Exporting setlist: <strong style={{color:'var(--text)'}}>{activeSetlist.setlist.name}</strong> ({activeSetlist.items.length} tracks)</div>
                    <div className="export-targets">
                      {([
                        ['json','DeckPrep JSON','Full setlist + cues + transitions (always safe).'],
                        ['csv','Universal CSV','Track list, BPM, key, energy, cue times.'],
                        ['m3u8','M3U8 playlist','Reference playlist with local file paths.'],
                        ['rekordbox','Rekordbox XML','Import into Rekordbox (playlist + cue marks).'],
                        ['mixxx','Mixxx CSV','Track/cue reference CSV for Mixxx.'],
                        ['serato','Serato cue sheet','CSV cue sheet for manual import/reference.'],
                        ['virtualdj','VirtualDJ cue sheet','CSV cue sheet for manual import/reference.'],
                        ['pdf','Printable PDF','DJ prep sheet incl. transition steps (A4/Letter).'],
                      ] as [string,string,string][]).map(([k,name,desc]) => (
                        <label className="check" key={k}>
                          <input type="checkbox" checked={!!exportTargets[k]} onChange={e=>setExportTargets({...exportTargets,[k]:e.target.checked})} />
                          <div><div className="name">{name}</div><div className="desc">{desc}</div></div>
                        </label>
                      ))}
                    </div>
                    <div className="actions">
                      <button className="btn primary" onClick={exportSetlist}>Export selected</button>
                      <button className="btn ghost" onClick={()=>setExportTargets({ json:true, csv:true, m3u8:true, rekordbox:true, mixxx:false, serato:false, virtualdj:false, pdf:true })}>Reset selection</button>
                      <a className="btn" href={apiUrl('/api/health')} target="_blank" rel="noreferrer">API health</a>
                    </div>
                    {exportResult && <pre className="log">{exportResult}</pre>}
                    {exportFiles.length > 0 && (
                      <div className="actions" style={{marginTop:10,flexWrap:'wrap'}}>
                        {exportFiles.map(f => <a key={f} className="btn small" href={api.exportDownloadUrl(f)} target="_blank" rel="noreferrer">↓ {f}</a>)}
                      </div>
                    )}
                    <div className="muted" style={{fontSize:12}}>
                      Safety: exports go to the local `backend/deckprep_data/exports` folder. Serato/VirtualDJ/Mixxx CSV outputs are reference cue sheets; they do not silently overwrite library databases.
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {page === 'settings' && settings && (
          <div className="stack">
            <div className="panel">
              <div className="panel-header">
                <div><h3>Settings</h3><div className="sub">Preferences are stored locally per installation.</div></div>
                <div className="actions"><button className="btn primary" onClick={saveSettings}>Save settings</button>{settingsSaved && <span className="pill good">{settingsSaved}</span>}</div>
              </div>
              <div className="panel-body">
                <div className="settings-grid">
                  <div className="field" style={{gridColumn:'1 / -1'}}>
                    <label>Backend URL (for the Vercel-hosted UI)</label>
                    <div style={{display:'flex',gap:8}}>
                      <input value={apiBaseInput} placeholder="http://localhost:8000" onChange={e=>setApiBaseInput(e.target.value)} />
                      <button className="btn" onClick={()=>{ setApiBase(apiBaseInput); setApiBaseInput(getApiBase()); checkBackend() }}>Apply &amp; test</button>
                    </div>
                    <div className="muted" style={{fontSize:11,marginTop:4}}>Leave as <code>http://localhost:8000</code> when DeckPrep runs on this computer. Use an HTTPS tunnel URL if you access Vercel from another device.</div>
                  </div>
                  <div className="field"><label>Analysis accuracy</label><select value={settings.analysisAccuracy} onChange={e=>setSettings({...settings,analysisAccuracy:e.target.value})}><option value="fast">Fast</option><option value="balanced">Balanced</option><option value="accurate">Accurate</option></select></div>
                  <div className="field"><label>Default energy curve</label><select value={settings.defaultEnergyCurve} onChange={e=>setSettings({...settings,defaultEnergyCurve:e.target.value})}><option value="warmup_peak_cooldown">Warm-up → Peak → Cooldown</option><option value="peak_only">Build to peak</option><option value="steady">Steady</option></select></div>
                  <div className="field"><label>BPM tolerance (±)</label><input type="number" value={settings.bpmTolerance} onChange={e=>setSettings({...settings,bpmTolerance:Number(e.target.value)})}/></div>
                  <div className="field"><label>Blend length (bars)</label><input type="number" value={settings.blendBars} onChange={e=>setSettings({...settings,blendBars:Number(e.target.value)})}/></div>
                  <div className="field"><label>Key notation</label><select value={settings.keyNotation} onChange={e=>setSettings({...settings,keyNotation:e.target.value})}><option value="camelot_and_classic">Camelot + classic</option><option value="camelot_only">Camelot only</option><option value="classic_only">Classic only</option></select></div>
                  <div className="field"><label>Transition style</label><select value={settings.transitionStyle} onChange={e=>setSettings({...settings,transitionStyle:e.target.value})}><option value="smooth">Smooth</option><option value="energetic">Energetic</option><option value="cut">Quick cuts</option></select></div>
                  <div className="field"><label>PDF paper size</label><select value={settings.pdfPaperSize} onChange={e=>setSettings({...settings,pdfPaperSize:e.target.value})}><option>A4</option><option>Letter</option></select></div>
                  <div className="field"><label>Animation speed</label><input type="number" step="0.25" min="0.25" max="4" value={settings.animationSpeed} onChange={e=>setSettings({...settings,animationSpeed:Number(e.target.value)})}/></div>
                </div>
                <div style={{marginTop:14}}>
                  {([
                    ['allowHalfDoubleBpm','Allow half/double BPM matching','Treat 80 BPM as compatible with 160 BPM.'],
                    ['autoAnalyzeOnImport','Auto-analyze on import','Start local analysis when files are added.'],
                    ['showBeginnerTips','Show beginner tips','Explain EQ/crossfader actions in Transition Studio.'],
                    ['reduceMotion','Reduce motion','Minimize animation movement (accessibility).'],
                    ['exportBackup','Backup before export','Prefer safe, opt-in, non-destructive exports.'],
                    ['pdfIncludeStoryboard','PDF includes step plan','Print transition steps in the PDF prep sheet.'],
                  ] as [string,string,string][]).map(([k,label,desc]) => (
                    <div className="toggle" key={k}>
                      <div><div className="tlabel">{label}</div><div className="tdesc">{desc}</div></div>
                      <input type="checkbox" checked={!!settings[k]} onChange={e=>setSettings({...settings,[k]:e.target.checked})}/>
                    </div>
                  ))}
                </div>
                <div className="muted" style={{fontSize:12,marginTop:12}}>Language is English by default. The data model is ready for future languages.</div>
              </div>
            </div>
          </div>
        )}
      </main>
    </div>
  )
}
