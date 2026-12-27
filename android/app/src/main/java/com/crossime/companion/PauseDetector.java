package com.crossime.companion;

import java.util.Arrays;

final class PauseDetector {
    static final int RATE = 16000, FRAME = 320;
    private final double[] levels = new double[150];
    private int position, lastSpeechEnd, onset, inFrame, frameCount;
    private double energy, floor = -70, lastLevel = -100;

    void feed(short[] pcm, int length) {
        for (int i = 0; i < length; i++) {
            double sample = pcm[i] / 32768.0;
            energy += sample * sample;
            if (++inFrame < FRAME) continue;
            position += FRAME;
            lastLevel = 10 * Math.log10(energy / FRAME + 1e-10);
            inFrame = 0;
            energy = 0;
            levels[frameCount++ % levels.length] = lastLevel;
            if (frameCount % 5 == 0) {
                double[] sorted = Arrays.copyOf(levels, Math.min(frameCount, levels.length));
                Arrays.sort(sorted);
                double percentile = (sorted.length - 1) * 0.15;
                int low = (int)percentile;
                floor = Math.min(-32, sorted[low] + (percentile - low) * (sorted[low + 1] - sorted[low]));
            }
            if (lastLevel > Math.max(-44, floor + 9)) {
                if (++onset >= 4) lastSpeechEnd = position;
            } else onset = 0;
        }
    }
    double silenceSeconds() { return (position - lastSpeechEnd) / (double)RATE; }
    boolean spokeSince(int from) { return lastSpeechEnd > from; }
    int position() { return position; }
    boolean speechStarted() { return lastSpeechEnd > 0; }
    double lastLevelDb() { return lastLevel; }
}
