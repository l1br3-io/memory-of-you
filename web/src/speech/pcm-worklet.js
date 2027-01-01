// The collector: one processor with one output, every block of channel 0
// kept until a stop message asks for them, and then all of it posted back
// and the collector emptied. Plain JavaScript: this runs in the audio
// thread, and no build step touches it.

class PcmCollector extends AudioWorkletProcessor {
  constructor() {
    super()
    this.blocks = []
    this.port.onmessage = (event) => {
      if (event.data !== 'stop') return
      const collected = this.blocks
      this.blocks = []
      const total = collected.reduce((sum, block) => sum + block.length, 0)
      const samples = new Float32Array(total)
      let at = 0
      for (const block of collected) {
        samples.set(block, at)
        at += block.length
      }
      this.port.postMessage(samples)
    }
  }

  process(inputs) {
    const input = inputs[0]
    if (input !== undefined && input[0] !== undefined) {
      this.blocks.push(new Float32Array(input[0]))
    }
    return true // the processor stays in the graph, pulled by the destination
  }
}

registerProcessor('pcm-collector', PcmCollector)
