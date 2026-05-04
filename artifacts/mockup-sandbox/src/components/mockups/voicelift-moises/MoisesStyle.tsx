import { useState, useRef } from "react";
import {
  Upload, Music, Mic2, Drum, Guitar, Play, Pause, Download,
  SkipBack, SkipForward, Volume2, ChevronDown, Plus, Search,
  Waves, Youtube, X, CheckCircle2, Loader2, Link2
} from "lucide-react";

const SONGS = [
  {
    id: 1,
    title: "Blinding Lights",
    artist: "The Weeknd",
    duration: "3:22",
    status: "done",
    progress: 100,
    thumbnail: "https://i.ytimg.com/vi/4NRXx6U8ABQ/maxresdefault.jpg",
    color: "#E11D48",
  },
  {
    id: 2,
    title: "Shape of You",
    artist: "Ed Sheeran",
    duration: "3:53",
    status: "processing",
    progress: 62,
    thumbnail: "https://i.ytimg.com/vi/JGwWNGJdvx8/maxresdefault.jpg",
    color: "#7C3AED",
  },
  {
    id: 3,
    title: "Levitating",
    artist: "Dua Lipa",
    duration: "3:23",
    status: "queued",
    progress: 0,
    thumbnail: "https://i.ytimg.com/vi/TUVcZfQe-Kw/maxresdefault.jpg",
    color: "#0EA5E9",
  },
  {
    id: 4,
    title: "Stay",
    artist: "The Kid LAROI, Justin Bieber",
    duration: "2:21",
    status: "queued",
    progress: 0,
    thumbnail: "https://i.ytimg.com/vi/kTJczUoc26U/maxresdefault.jpg",
    color: "#F59E0B",
  },
];

const STEMS = [
  { key: "vocals", label: "Vocals", icon: Mic2, color: "#8B5CF6" },
  { key: "music", label: "Music", icon: Music, color: "#3B82F6" },
  { key: "drums", label: "Drums", icon: Drum, color: "#EC4899" },
  { key: "bass", label: "Bass", icon: Guitar, color: "#10B981" },
];

function WaveformBars({ color = "#8B5CF6", active = false }: { color?: string; active?: boolean }) {
  const bars = Array.from({ length: 40 }, (_, i) => {
    const heights = [20, 35, 15, 45, 30, 55, 25, 60, 40, 70, 35, 50, 20, 65, 45, 30, 55, 25, 75, 50,
      35, 60, 20, 45, 30, 70, 25, 55, 40, 35, 65, 50, 20, 75, 30, 45, 60, 25, 50, 35];
    return heights[i % heights.length];
  });
  return (
    <div className="flex items-center gap-[2px] h-10">
      {bars.map((h, i) => (
        <div
          key={i}
          className="rounded-full flex-1 transition-all duration-300"
          style={{
            height: `${active ? h : h * 0.5}%`,
            background: active ? color : "rgba(255,255,255,0.15)",
            minWidth: 2,
          }}
        />
      ))}
    </div>
  );
}

function StatusBadge({ status, progress }: { status: string; progress: number }) {
  if (status === "done") return (
    <span className="flex items-center gap-1 text-xs font-medium text-emerald-400">
      <CheckCircle2 className="w-3.5 h-3.5" /> Ready
    </span>
  );
  if (status === "processing") return (
    <span className="flex items-center gap-1 text-xs font-medium text-violet-400">
      <Loader2 className="w-3.5 h-3.5 animate-spin" /> {progress}%
    </span>
  );
  return <span className="text-xs text-white/30 font-medium">Queued</span>;
}

export function MoisesStyle() {
  const [selected, setSelected] = useState<number>(1);
  const [playing, setPlaying] = useState(false);
  const [activeStems, setActiveStems] = useState<Record<string, boolean>>({ vocals: true, music: false, drums: false, bass: false });
  const [urlInput, setUrlInput] = useState("");
  const [tab, setTab] = useState<"library" | "upload">("library");
  const [vol, setVol] = useState(80);
  const [seek, setSeek] = useState(38);
  const selectedSong = SONGS.find((s) => s.id === selected) ?? SONGS[0];

  const toggleStem = (key: string) => setActiveStems((p) => ({ ...p, [key]: !p[key] }));

  return (
    <div className="min-h-screen bg-[#080810] text-white flex flex-col overflow-hidden font-['Inter',sans-serif]" style={{ fontFamily: "'Inter', system-ui, sans-serif" }}>

      {/* ── Top nav ───────────────────────────────── */}
      <nav className="flex items-center justify-between px-6 py-3 border-b border-white/[0.06] bg-[#0C0C18]/80 backdrop-blur-sm shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-violet-500 to-purple-700 flex items-center justify-center shadow-lg shadow-violet-900/40">
            <Waves className="w-4 h-4 text-white" />
          </div>
          <span className="text-base font-bold tracking-tight text-white">VoiceLift</span>
        </div>
        <div className="flex items-center gap-2">
          <button className="flex items-center gap-2 bg-white/[0.05] hover:bg-white/[0.09] transition-colors rounded-full px-4 py-1.5 text-sm text-white/70">
            <Search className="w-3.5 h-3.5" /> Search
          </button>
          <button className="flex items-center gap-2 bg-violet-600 hover:bg-violet-500 transition-colors rounded-full px-4 py-1.5 text-sm font-medium shadow-lg shadow-violet-900/30">
            <Plus className="w-3.5 h-3.5" /> New Track
          </button>
        </div>
      </nav>

      <div className="flex flex-1 min-h-0">
        {/* ── Left sidebar: song list ─────────────────── */}
        <div className="w-72 border-r border-white/[0.06] flex flex-col bg-[#0A0A16] shrink-0">
          {/* Tabs */}
          <div className="flex gap-1 p-3 border-b border-white/[0.06]">
            {(["library", "upload"] as const).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`flex-1 py-1.5 rounded-lg text-xs font-medium transition-all capitalize ${tab === t ? "bg-violet-600/20 text-violet-400" : "text-white/40 hover:text-white/60"}`}
              >
                {t === "library" ? "Library" : "Add Songs"}
              </button>
            ))}
          </div>

          {tab === "library" ? (
            <div className="flex-1 overflow-y-auto py-2 space-y-0.5 px-2">
              {SONGS.map((song) => (
                <button
                  key={song.id}
                  onClick={() => setSelected(song.id)}
                  className={`w-full flex items-center gap-3 p-2.5 rounded-xl transition-all text-left group ${selected === song.id ? "bg-white/[0.07]" : "hover:bg-white/[0.04]"}`}
                >
                  <div className="relative w-10 h-10 rounded-lg overflow-hidden shrink-0">
                    <img src={song.thumbnail} alt={song.title} className="w-full h-full object-cover" onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
                    <div className="absolute inset-0 rounded-lg" style={{ background: `linear-gradient(135deg, ${song.color}44, ${song.color}22)` }} />
                    {selected === song.id && playing && (
                      <div className="absolute inset-0 flex items-center justify-center bg-black/30">
                        <div className="flex items-end gap-0.5 h-4">
                          {[1, 2, 3].map((b) => (
                            <div key={b} className="w-0.5 bg-white rounded-full animate-bounce" style={{ height: `${b * 4 + 4}px`, animationDelay: `${b * 0.1}s` }} />
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-sm font-medium text-white truncate leading-tight">{song.title}</div>
                    <div className="text-xs text-white/40 truncate mt-0.5">{song.artist}</div>
                  </div>
                  <StatusBadge status={song.status} progress={song.progress} />
                </button>
              ))}
            </div>
          ) : (
            <div className="flex-1 p-3 space-y-3">
              <div
                className="border-2 border-dashed border-white/10 rounded-2xl p-6 flex flex-col items-center gap-3 hover:border-violet-500/40 hover:bg-violet-500/5 transition-all cursor-pointer"
              >
                <div className="w-12 h-12 rounded-2xl bg-violet-600/15 flex items-center justify-center">
                  <Upload className="w-5 h-5 text-violet-400" />
                </div>
                <div className="text-center">
                  <div className="text-sm font-medium text-white/80">Drop audio file</div>
                  <div className="text-xs text-white/30 mt-1">MP3, WAV, M4A, FLAC</div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1 h-px bg-white/[0.06]" />
                <span className="text-xs text-white/25">or</span>
                <div className="flex-1 h-px bg-white/[0.06]" />
              </div>
              <div className="flex items-center gap-2 bg-white/[0.05] rounded-xl px-3 py-2.5 border border-white/[0.08]">
                <Youtube className="w-4 h-4 text-red-400 shrink-0" />
                <input
                  className="flex-1 bg-transparent text-sm text-white/70 placeholder-white/20 outline-none"
                  placeholder="Paste YouTube link…"
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                />
                {urlInput && (
                  <button onClick={() => setUrlInput("")} className="text-white/30 hover:text-white/60">
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <button className="w-full py-2.5 rounded-xl bg-violet-600 hover:bg-violet-500 transition-colors text-sm font-semibold shadow-lg shadow-violet-900/30">
                Separate Stems
              </button>
            </div>
          )}
        </div>

        {/* ── Main content area ────────────────────────── */}
        <div className="flex-1 flex flex-col min-w-0">
          {/* Song header */}
          <div className="flex items-center gap-5 p-5 border-b border-white/[0.06]">
            <div className="relative w-16 h-16 rounded-2xl overflow-hidden shrink-0 shadow-2xl">
              <img src={selectedSong.thumbnail} alt={selectedSong.title} className="w-full h-full object-cover" onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
              <div className="absolute inset-0 rounded-2xl" style={{ background: `linear-gradient(135deg, ${selectedSong.color}55, transparent)` }} />
            </div>
            <div className="flex-1 min-w-0">
              <h2 className="text-xl font-bold text-white leading-tight">{selectedSong.title}</h2>
              <p className="text-sm text-white/50 mt-0.5">{selectedSong.artist}</p>
              {selectedSong.status === "processing" && (
                <div className="mt-2 flex items-center gap-2">
                  <div className="flex-1 bg-white/[0.07] rounded-full h-1.5 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-violet-500 to-purple-400 transition-all duration-1000"
                      style={{ width: `${selectedSong.progress}%` }}
                    />
                  </div>
                  <span className="text-xs text-violet-400 font-medium shrink-0">{selectedSong.progress}%</span>
                </div>
              )}
            </div>
            {selectedSong.status === "done" && (
              <button className="flex items-center gap-2 bg-white/[0.06] hover:bg-white/[0.1] transition-colors rounded-full px-4 py-2 text-sm text-white/70 shrink-0">
                <Download className="w-3.5 h-3.5" /> Export
              </button>
            )}
          </div>

          {/* Stems grid */}
          {selectedSong.status === "done" ? (
            <div className="flex-1 p-5 grid grid-cols-2 gap-3 content-start overflow-y-auto">
              {STEMS.map((stem) => {
                const Icon = stem.icon;
                const active = activeStems[stem.key];
                return (
                  <div
                    key={stem.key}
                    onClick={() => toggleStem(stem.key)}
                    className={`relative rounded-2xl p-4 cursor-pointer transition-all border ${
                      active
                        ? "border-transparent shadow-lg"
                        : "border-white/[0.06] bg-white/[0.03] hover:bg-white/[0.05]"
                    }`}
                    style={active ? {
                      background: `linear-gradient(135deg, ${stem.color}18, ${stem.color}08)`,
                      borderColor: `${stem.color}35`,
                      boxShadow: `0 4px 24px ${stem.color}20`,
                    } : {}}
                  >
                    <div className="flex items-center justify-between mb-3">
                      <div className="flex items-center gap-2.5">
                        <div
                          className="w-8 h-8 rounded-xl flex items-center justify-center"
                          style={{ background: active ? `${stem.color}25` : "rgba(255,255,255,0.05)" }}
                        >
                          <Icon className="w-4 h-4" style={{ color: active ? stem.color : "rgba(255,255,255,0.4)" }} />
                        </div>
                        <div>
                          <div className={`text-sm font-semibold ${active ? "text-white" : "text-white/50"}`}>{stem.label}</div>
                        </div>
                      </div>
                      <div
                        className={`w-10 h-5 rounded-full relative transition-all ${active ? "bg-violet-500" : "bg-white/10"}`}
                      >
                        <div className={`absolute top-0.5 w-4 h-4 rounded-full bg-white shadow transition-all ${active ? "left-5" : "left-0.5"}`} />
                      </div>
                    </div>
                    <WaveformBars color={stem.color} active={active} />
                    <div className="mt-2 flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <button className="w-6 h-6 rounded-full flex items-center justify-center bg-white/[0.07] hover:bg-white/[0.12] transition-colors">
                          {active && playing ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" style={{ marginLeft: 1 }} />}
                        </button>
                        <Volume2 className="w-3 h-3 text-white/30" />
                        <div className="w-14 h-1 bg-white/10 rounded-full overflow-hidden">
                          <div className="h-full bg-white/30 rounded-full" style={{ width: "80%" }} />
                        </div>
                      </div>
                      <button
                        className="flex items-center gap-1 text-xs font-medium rounded-full px-2.5 py-1 transition-all"
                        style={active ? { background: `${stem.color}25`, color: stem.color } : { background: "rgba(255,255,255,0.05)", color: "rgba(255,255,255,0.35)" }}
                      >
                        <Download className="w-3 h-3" /> Save
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : selectedSong.status === "processing" ? (
            <div className="flex-1 flex flex-col items-center justify-center gap-5 p-8">
              <div className="relative w-20 h-20">
                <div className="absolute inset-0 rounded-full border-2 border-violet-500/20" />
                <div className="absolute inset-0 rounded-full border-2 border-t-violet-500 animate-spin" />
                <div className="absolute inset-3 rounded-full bg-violet-600/10 flex items-center justify-center">
                  <Waves className="w-7 h-7 text-violet-400" />
                </div>
              </div>
              <div className="text-center">
                <div className="text-base font-semibold text-white">Separating Stems</div>
                <div className="text-sm text-white/40 mt-1">AI is analyzing the audio…</div>
              </div>
              <div className="w-56 bg-white/[0.06] rounded-full h-2 overflow-hidden">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-violet-500 to-purple-400"
                  style={{ width: `${selectedSong.progress}%` }}
                />
              </div>
            </div>
          ) : (
            <div className="flex-1 flex flex-col items-center justify-center gap-3 p-8 text-center">
              <div className="w-14 h-14 rounded-2xl bg-white/[0.04] flex items-center justify-center">
                <Music className="w-6 h-6 text-white/20" />
              </div>
              <div className="text-sm text-white/30">Waiting in queue…</div>
            </div>
          )}
        </div>
      </div>

      {/* ── Bottom playback bar ─────────────────────────── */}
      {selectedSong.status === "done" && (
        <div className="shrink-0 border-t border-white/[0.06] bg-[#0A0A16]/90 backdrop-blur-xl px-6 py-3">
          <div className="flex items-center gap-4 max-w-4xl mx-auto">
            {/* Song info */}
            <div className="flex items-center gap-3 w-44 shrink-0">
              <div className="w-9 h-9 rounded-lg overflow-hidden">
                <img src={selectedSong.thumbnail} alt={selectedSong.title} className="w-full h-full object-cover" onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
              </div>
              <div className="min-w-0">
                <div className="text-xs font-semibold text-white truncate">{selectedSong.title}</div>
                <div className="text-xs text-white/35 truncate">{selectedSong.artist}</div>
              </div>
            </div>

            {/* Controls + seeker */}
            <div className="flex-1 flex flex-col items-center gap-1.5">
              <div className="flex items-center gap-4">
                <button className="text-white/30 hover:text-white/60 transition-colors">
                  <SkipBack className="w-4 h-4" />
                </button>
                <button
                  onClick={() => setPlaying((p) => !p)}
                  className="w-9 h-9 rounded-full bg-white flex items-center justify-center hover:bg-white/90 transition-colors shadow-lg"
                >
                  {playing
                    ? <Pause className="w-4 h-4 text-black" />
                    : <Play className="w-4 h-4 text-black" style={{ marginLeft: 2 }} />}
                </button>
                <button className="text-white/30 hover:text-white/60 transition-colors">
                  <SkipForward className="w-4 h-4" />
                </button>
              </div>
              <div className="w-full flex items-center gap-2">
                <span className="text-[10px] text-white/30 w-7 text-right tabular-nums">1:18</span>
                <div
                  className="flex-1 h-1 bg-white/[0.08] rounded-full overflow-hidden cursor-pointer"
                  onClick={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    setSeek(Math.round(((e.clientX - rect.left) / rect.width) * 100));
                  }}
                >
                  <div className="h-full bg-violet-500 rounded-full relative" style={{ width: `${seek}%` }}>
                    <div className="absolute right-0 top-1/2 -translate-y-1/2 w-2.5 h-2.5 rounded-full bg-white shadow-md border-2 border-violet-400" />
                  </div>
                </div>
                <span className="text-[10px] text-white/30 w-7 tabular-nums">{selectedSong.duration}</span>
              </div>
            </div>

            {/* Volume */}
            <div className="flex items-center gap-2 w-32 shrink-0 justify-end">
              <Volume2 className="w-3.5 h-3.5 text-white/30" />
              <div
                className="w-20 h-1 bg-white/[0.08] rounded-full overflow-hidden cursor-pointer"
                onClick={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  setVol(Math.round(((e.clientX - rect.left) / rect.width) * 100));
                }}
              >
                <div className="h-full bg-white/40 rounded-full" style={{ width: `${vol}%` }} />
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
