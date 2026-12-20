const sampleRate = 16000;
const maxDuration = 15 * 60;
let recognizer;

async function decodeSpeech(bytes) {
  const decoder = new OfflineAudioContext(1, 1, sampleRate);
  let audio;
  try {
    audio = await decoder.decodeAudioData(bytes);
  } catch {
    throw new Error("This browser could not read an audio track. Try a WAV or MP3 export, or paste a transcript.");
  }
  if (audio.duration > maxDuration) {
    throw new Error("The demo supports up to 15 minutes per recording. Trim the file or paste a transcript.");
  }
  if (audio.numberOfChannels === 1) return audio.getChannelData(0);
  const mono = new Float32Array(audio.length);
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const samples = audio.getChannelData(c);
    for (let i = 0; i < samples.length; i++) mono[i] += samples[i] / audio.numberOfChannels;
  }
  return mono;
}

export async function transcribe(bytes, setStatus, audioReady = () => {}) {
  setStatus("Reading the audio track…");
  const samples = await decodeSpeech(bytes);
  audioReady();
  if (!recognizer) {
    setStatus("Loading the speech model. The first download can take a minute or two…");
    try {
      const {env, pipeline} = await import("https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1");
      env.allowLocalModels = false;
      env.backends.onnx.wasm.numThreads = 1;
      recognizer = await pipeline("automatic-speech-recognition", "Xenova/whisper-tiny.en", {
        device: "wasm", dtype: "q8"
      });
    } catch {
      throw new Error("The speech model could not load. Try a current browser with internet access, or paste a transcript.");
    }
  }
  setStatus("Transcribing in this browser. Leave the tab open…");
  const output = await recognizer(samples, {chunk_length_s: 28, stride_length_s: 4});
  if (!output.text?.trim()) throw new Error("No speech was found. Try a clearer recording or paste a transcript.");
  return output.text;
}
