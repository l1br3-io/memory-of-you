// The one seam that touches an audio element and a Blob URL: everything
// else on the page asks this to play and hears started and done. The Blob
// stays in memory; its URL is made for the element, and revoked exactly
// once, at the end of the audio, at a stop, or when the browser refused to
// play. Nothing here is written to storage, and nothing outlives the
// playback but the element the caller made.

export interface Player {
  // Settled as the browser settles the play: resolved when it began,
  // rejected when it refused (Behaviour 13). A play that returns nothing,
  // as an old browser's does, is taken as started.
  started: Promise<void>
  // Resolved at the end of the audio, at a stop, or at a refusal.
  done: Promise<void>
  // The second press: the element paused, its source dropped, the URL
  // revoked.
  stop(): void
}

export function playBlob(
  blob: Blob,
  makeAudio: () => HTMLAudioElement = () => new Audio(),
): Player {
  const url = URL.createObjectURL(blob)
  const audio = makeAudio()
  audio.src = url

  // Exactly once, wherever the playback ends.
  let revoked = false
  const revoke = () => {
    if (revoked) return
    revoked = true
    URL.revokeObjectURL(url)
  }

  let settleStarted: (() => void) | null = null
  let refuseStarted: ((reason: unknown) => void) | null = null
  const started = new Promise<void>((resolve, reject) => {
    settleStarted = resolve
    refuseStarted = reject
  })
  let settleDone: (() => void) | null = null
  const done = new Promise<void>((resolve) => {
    settleDone = resolve
  })

  const end = () => {
    revoke()
    settleDone?.()
  }
  // On the element, and not on the document: the event does not bubble.
  audio.addEventListener('ended', end)

  const playing = audio.play()
  if (playing === undefined) {
    // No promise came back, so nothing can refuse: the play is taken as
    // started, as Behaviour 13 says.
    settleStarted?.()
  } else {
    playing.then(
      () => settleStarted?.(),
      (reason: unknown) => {
        revoke()
        settleDone?.()
        refuseStarted?.(reason)
      },
    )
  }

  return {
    started,
    done,
    stop() {
      audio.pause()
      audio.src = ''
      end()
    },
  }
}
