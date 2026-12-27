package com.crossime.companion;

import java.io.IOException;
import java.util.Map;

interface SyncStorage {
    Map<String, byte[]> readDeviceSnapshots(String deviceId) throws IOException;
    boolean writePeerSnapshotIfChanged(String peerId, String snapshotName, byte[] data) throws IOException;
}
