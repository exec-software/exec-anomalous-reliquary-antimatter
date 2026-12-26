import { rms } from './pcm';

/** The v55 Auto detect onset gate keeps 400 ms locally and requires 280 ms of stronger speech. */
export class SpeechOnset {
  private rate = 0;
  private count = 0;
  private voiced = 0;
  private frames: Float32Array[] = [];

  push(input: Float32Array, rate: number): boolean {
    if (!Number.isFinite(rate) || rate < 8000 || rate > 192000 || !input.length || input.length > rate / 2) return false;
    if (this.rate !== rate) this.reset();
    this.rate = rate;
    const limit = Math.floor(rate * .4);
    const samples = input.slice(-limit);
    this.frames.push(samples);
    this.count += samples.length;
    while (this.count - this.frames[0].length >= limit || this.frames.length > 256) {
      const expired = this.frames.shift()!;
      this.count -= expired.length;
      expired.fill(0);
    }
    if (this.count > limit) {
      const excess = this.count - limit;
      this.frames[0].subarray(0, excess).fill(0);
      this.frames[0] = this.frames[0].subarray(excess);
      this.count = limit;
    }
    this.voiced = rms(input) >= .035 ? this.voiced + input.length : 0;
    return this.voiced >= rate * .28;
  }

  drain(consume: (samples: Float32Array, rate: number) => void): void {
    try { for (const samples of this.frames) consume(samples, this.rate); }
    finally { this.reset(); }
  }

  reset(): void {
    for (const frame of this.frames) frame.fill(0);
    this.frames = [];
    this.rate = 0;
    this.count = 0;
    this.voiced = 0;
  }
}
