// All sounds for the Pi screen, made from plain waves as they play. No audio files.
// Times are in seconds. The crate sounds follow drop.css: alert at 0, shakes from 0.7, opens at 2.
const OPEN = 2;
const hz = midi => 440 * 2 ** ((midi - 69) / 12);

// One note. `to` slides the pitch, `hold` keeps it loud until the end instead of fading at once.
function tone(a, at, { midi, freq = hz(midi), to = freq, length = 0.1, volume = 0.2, wave = "square", hold = false, wobble = 0 }) {
  const osc = a.ctx.createOscillator(), gain = a.ctx.createGain(), t = a.start + at, end = t + length;
  osc.type = wave;
  osc.frequency.setValueAtTime(freq, t);
  if (to !== freq) osc.frequency.exponentialRampToValueAtTime(to, end);
  if (wobble) {
    const lfo = a.ctx.createOscillator(), depth = a.ctx.createGain();
    lfo.frequency.value = 6;
    depth.gain.value = wobble;
    lfo.connect(depth).connect(osc.detune);
    lfo.start(t);
    lfo.stop(end);
  }
  gain.gain.setValueAtTime(0.0001, t);
  gain.gain.linearRampToValueAtTime(volume, t + 0.004);
  if (hold) gain.gain.setValueAtTime(volume, t + length * 0.6);
  gain.gain.exponentialRampToValueAtTime(0.0001, end);
  osc.connect(gain).connect(a.out);
  osc.start(t);
  osc.stop(end);
}

// A burst of noise, for rattles and explosions. The filter slides from `from` to `to`.
function noise(a, at, { length = 0.08, volume = 0.2, from = 3000, to = from, type = "bandpass" }) {
  const size = Math.ceil(a.ctx.sampleRate * length), buffer = a.ctx.createBuffer(1, size, a.ctx.sampleRate);
  const data = buffer.getChannelData(0), source = a.ctx.createBufferSource();
  for (let i = 0, held = 0; i < size; i++) data[i] = held = i % 4 ? held : Math.random() * 2 - 1;  // crunchy
  const filter = a.ctx.createBiquadFilter(), gain = a.ctx.createGain(), t = a.start + at;
  source.buffer = buffer;
  filter.type = type;
  filter.frequency.setValueAtTime(from, t);
  filter.frequency.exponentialRampToValueAtTime(to, t + length);
  gain.gain.setValueAtTime(volume, t);
  gain.gain.exponentialRampToValueAtTime(0.0001, t + length);
  source.connect(filter).connect(gain).connect(a.out);
  source.start(t);
}

const run = (a, at, notes, step, options) => notes.forEach((midi, i) => tone(a, at + i * step, { midi, ...options }));
const chord = (a, at, notes, options) => notes.forEach(midi => tone(a, at, { midi, ...options }));
const sparkle = (a, at, notes, count, step, volume) => {
  for (let i = 0; i < count; i++) {
    tone(a, at + i * step, { midi: notes[i % notes.length] + 12 * (Math.floor(i / notes.length) % 2), length: 0.14,
                             volume: volume * (1 - i / count / 1.3), wave: "triangle" });
  }
};

function crate(a, tier) {
  for (const at of [0, 0.4]) run(a, at, [76, 83], 0.13, { length: 0.2, volume: 0.5 });
  [0.82, 0.88, 0.94, 1.24, 1.32, 1.52, 1.61, 1.71].forEach((at, i) => {
    noise(a, at, { length: 0.06, volume: 0.16 + i * 0.02, from: 900 + i * 220 });
    tone(a, at, { freq: 90 + i * 14, to: 50, length: 0.07, volume: 0.18, wave: "triangle" });
  });
  // The rarer it is, the more the crate strains before it opens.
  if (tier >= 3) tone(a, 1.1, { freq: 130, to: 130 * 2 ** (tier - 2), length: 0.9, volume: 0.03 * tier, wave: "sawtooth", hold: true });
  if (tier >= 5) noise(a, 1.1, { length: 0.9, volume: 0.1, from: 400, to: 6000 });
  noise(a, OPEN, { length: 0.12 + tier * 0.09, volume: 0.25 + tier * 0.05, from: 5000, to: 200, type: "lowpass" });
  tone(a, OPEN, { freq: 150 + tier * 15, to: 38, length: 0.15 + tier * 0.08, volume: 0.4, wave: "triangle" });
}

// What each rarity sings once the crate is open.
const JINGLES = [
  a => run(a, OPEN + 0.1, [67, 64], 0.16, { length: 0.3, volume: 0.6, wave: "triangle" }),
  a => run(a, OPEN + 0.1, [72, 76, 79], 0.1, { length: 0.28, volume: 0.35 }),
  a => {
    run(a, OPEN + 0.1, [72, 76, 79, 84], 0.085, { length: 0.2, volume: 0.26 });
    chord(a, OPEN + 0.46, [76, 79, 84], { length: 0.8, volume: 0.14 });
    tone(a, OPEN + 0.46, { midi: 48, length: 0.6, volume: 0.25, wave: "triangle" });
  },
  a => {
    run(a, OPEN + 0.1, [69, 72, 76, 81, 76, 81, 84, 88], 0.075, { length: 0.14, volume: 0.14 });
    chord(a, OPEN + 0.75, [69, 76, 81, 85], { length: 1.2, volume: 0.085, hold: true, wobble: 8 });
    tone(a, OPEN + 0.75, { midi: 45, length: 1.2, volume: 0.28, wave: "triangle", hold: true });
    sparkle(a, OPEN + 0.85, [81, 85, 88, 93], 12, 0.08, 0.1);
  },
  a => {  // a fanfare: ta ta ta TAA, ta TAAA
    const at = OPEN + 0.15;
    [[0, 0.1], [0.13, 0.1], [0.26, 0.1], [0.39, 0.4], [0.82, 0.14]].forEach(([when, length], i) => {
      const root = [67, 67, 67, 72, 74][i];
      chord(a, at + when, [root, root - 5, root + 4], { length: length + 0.06, volume: 0.1, hold: true });
      tone(a, at + when, { midi: root - 24, length: length + 0.06, volume: 0.26, wave: "triangle", hold: true });
    });
    chord(a, at + 1, [67, 72, 76, 79, 84], { length: 1.9, volume: 0.075, hold: true, wobble: 10 });
    tone(a, at + 1, { midi: 36, length: 1.9, volume: 0.32, wave: "triangle", hold: true });
    noise(a, at + 1, { length: 0.7, volume: 0.14, from: 7000, to: 2500 });
    sparkle(a, at + 1.1, [84, 88, 91, 96], 20, 0.08, 0.11);
  },
  a => {  // exotic: a huge drop, then three rising power chords and a shower of notes
    tone(a, OPEN, { freq: 220, to: 28, length: 1, volume: 0.5, wave: "triangle", hold: true });
    tone(a, OPEN, { freq: 1760, to: 110, length: 0.5, volume: 0.1, wave: "sawtooth" });
    [[0.55, 56, 0.5], [1.05, 58, 0.5], [1.55, 60, 2.9]].forEach(([when, root, length]) => {
      chord(a, OPEN + when, [root, root + 7, root + 12, root + 16, root + 19], { length, volume: 0.07, hold: true, wobble: 6 });
      tone(a, OPEN + when, { midi: root + 12.08, length, volume: 0.05, wave: "sawtooth", hold: true });
      tone(a, OPEN + when, { midi: root - 24, length, volume: 0.34, wave: "triangle", hold: true });
      noise(a, OPEN + when, { length: 0.35, volume: 0.2, from: 6000, to: 800 });
      run(a, OPEN + when, [12, 16, 19, 24, 28, 24].map(n => root + n + 12), 0.08, { length: 0.1, volume: 0.07 });
    });
    sparkle(a, OPEN + 2.05, [84, 88, 91, 96, 100], 28, 0.08, 0.12);
    run(a, OPEN + 3.3, [84, 88, 91, 96], 0.07, { length: 0.5, volume: 0.07, wobble: 12 });
  },
];

const SOUNDS = {
  tap: a => tone(a, 0, { midi: 84, length: 0.05, volume: 0.3 }),
  send: a => tone(a, 0, { freq: 330, to: 1320, length: 0.16, volume: 0.35 }),
  redo: a => run(a, 0, [72, 79, 74, 81, 76], 0.05, { length: 0.05, volume: 0.12 }),
  skip: a => tone(a, 0, { freq: 500, to: 120, length: 0.18, volume: 0.35 }),
  scan: a => [0, 0.2, 0.4].forEach((at, i) => tone(a, at, { midi: 88, length: 0.18, volume: 0.17 - i * 0.05, wave: "triangle" })),
  good: a => run(a, 0, [79, 84, 88], 0.07, { length: 0.14, volume: 0.15 }),
  bad: a => run(a, 0, [50, 45], 0.14, { length: 0.16, volume: 0.17 }),
};

function compose(ctx, name, tier) {
  const out = ctx.createDynamicsCompressor(), master = ctx.createGain(), echo = ctx.createDelay(), feedback = ctx.createGain();
  out.threshold.value = -14;
  master.gain.value = tier ? 0.75 : 1.8;
  echo.delayTime.value = 0.16;
  feedback.gain.value = tier >= 3 ? 0.28 : 0;  // rare and up ring on
  out.connect(master).connect(ctx.destination);
  out.connect(echo).connect(feedback).connect(echo);
  feedback.connect(master);
  const a = { ctx, out, start: ctx.currentTime + 0.02 };
  if (tier) {
    crate(a, tier);
    JINGLES[tier - 1](a);
  } else SOUNDS[name](a);
  return master;
}

let speaker, sleepTimer, crateSound;
async function play(name, tier = 0) {
  if ($("#kiosk").dataset.sound !== "1") return;
  speaker ??= new AudioContext();
  clearTimeout(sleepTimer);
  sleepTimer = setTimeout(() => speaker.suspend(), 15000);  // an idle speaker can hiss
  await speaker.resume();
  const master = compose(speaker, name, tier);
  if (tier) crateSound = master;
  setTimeout(() => master.disconnect(), 12000);
}
