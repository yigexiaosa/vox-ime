package com.crossime.companion;

import java.nio.*;

final class WavEncoder {
    static byte[] encodePcm16Mono(short[] samples, int length, int sampleRate) {
        if (length < 0 || length > samples.length || sampleRate <= 0) throw new IllegalArgumentException();
        int bytes = Math.multiplyExact(length, 2);
        ByteBuffer wav = ByteBuffer.allocate(Math.addExact(44, bytes)).order(ByteOrder.LITTLE_ENDIAN);
        wav.putInt(0x46464952).putInt(36 + bytes).putInt(0x45564157).putInt(0x20746d66).putInt(16);
        wav.putShort((short)1).putShort((short)1).putInt(sampleRate).putInt(sampleRate * 2);
        wav.putShort((short)2).putShort((short)16).putInt(0x61746164).putInt(bytes);
        wav.asShortBuffer().put(samples, 0, length);
        return wav.array();
    }
    static float[] pcm16ToFloat(short[] samples, int offset, int length) {
        float[] result = new float[length];
        for (int i = 0; i < length; i++) result[i] = samples[offset + i] / 32768f;
        return result;
    }
}
