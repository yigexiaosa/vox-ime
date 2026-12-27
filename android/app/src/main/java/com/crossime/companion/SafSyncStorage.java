package com.crossime.companion;

import android.content.ContentResolver;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import java.io.*;
import java.util.*;

final class SafSyncStorage implements SyncStorage {
    static final String PROVIDER = "org.fcitx.fcitx5.android.provider";
    private static final String[] COLUMNS = { Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME,
            Document.COLUMN_MIME_TYPE };
    private final ContentResolver resolver;
    private final Uri tree;
    private final Uri root;

    SafSyncStorage(ContentResolver resolver, Uri tree) throws IOException {
        this.resolver = resolver;
        this.tree = tree;
        if (!PROVIDER.equals(tree.getAuthority()) || !DocumentsContract.isTreeUri(tree)) throw new IOException();
        Uri selected = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
        String name = displayName(selected);
        if ("sync".equals(name)) root = selected;
        else if ("rime".equals(name)) root = children(selected, true).get("sync");
        else throw new IOException("Select the Rime sync folder");
        if (root == null) throw new IOException("Missing sync folder");
    }

    private String displayName(Uri document) throws IOException {
        try (Cursor cursor = resolver.query(document, COLUMNS, null, null, null)) {
            if (cursor == null || !cursor.moveToFirst()) throw new IOException("Missing document");
            return cursor.getString(1);
        }
    }

    private Map<String, Uri> children(Uri parent, boolean folders) throws IOException {
        Uri listing = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent));
        Map<String, Uri> result = new TreeMap<>();
        try (Cursor cursor = resolver.query(listing, COLUMNS, null, null, null)) {
            if (cursor == null) throw new IOException("Cannot list folder");
            while (cursor.moveToNext()) {
                if (folders != Document.MIME_TYPE_DIR.equals(cursor.getString(2))) continue;
                String name = cursor.getString(1);
                if (!(folders ? SyncNames.isDevice(name) : SyncNames.isSnapshot(name))) continue;
                Uri uri = DocumentsContract.buildDocumentUriUsingTree(tree, cursor.getString(0));
                if (result.put(name, uri) != null) throw new IOException("Duplicate document");
            }
        }
        return result;
    }

    private Uri create(Uri parent, String type, String name) throws IOException {
        Uri created = DocumentsContract.createDocument(resolver, parent, type, name);
        if (created == null) throw new IOException("Creation failed");
        if (!name.equals(displayName(created))) {
            DocumentsContract.deleteDocument(resolver, created);
            throw new IOException("Provider changed the requested name");
        }
        return created;
    }

    private byte[] read(Uri document) throws IOException {
        try (InputStream input = resolver.openInputStream(document)) {
            if (input == null) throw new IOException("Cannot read snapshot");
            return WebDavClient.readBounded(input);
        }
    }

    @Override public Map<String, byte[]> readDeviceSnapshots(String deviceId) throws IOException {
        if (!SyncNames.isDevice(deviceId)) throw new IllegalArgumentException();
        Uri device = children(root, true).get(deviceId);
        if (device == null) throw new FileNotFoundException("Missing device folder");
        Map<String, byte[]> snapshots = new TreeMap<>();
        long total = 0;
        for (var entry : children(device, false).entrySet()) {
            byte[] data = read(entry.getValue());
            total += data.length;
            if (total > WebDavClient.MAX_BYTES) throw new IOException("Snapshot set too large");
            snapshots.put(entry.getKey(), data);
        }
        return snapshots;
    }

    private void write(Uri target, byte[] data) throws IOException {
        try (OutputStream output = resolver.openOutputStream(target, "wt")) {
            if (output == null) throw new IOException("Cannot write snapshot");
            output.write(data);
        }
    }

    @Override public boolean writePeerSnapshotIfChanged(String peerId, String name, byte[] data) throws IOException {
        if (!SyncNames.isDevice(peerId) || !SyncNames.isSnapshot(name) || data.length == 0) throw new IllegalArgumentException();
        Uri peer = children(root, true).get(peerId);
        if (peer == null) peer = create(root, Document.MIME_TYPE_DIR, peerId);
        Uri target = children(peer, false).get(name);
        byte[] previous = target == null ? null : read(target);
        if (Arrays.equals(previous, data)) return false;
        if (target == null) target = create(peer, "application/octet-stream", name);
        try {
            write(target, data);
            if (!Arrays.equals(read(target), data)) throw new IOException("Incomplete write");
        } catch (IOException | RuntimeException failure) {
            if (previous == null) DocumentsContract.deleteDocument(resolver, target);
            else write(target, previous);
            throw failure;
        }
        return true;
    }
}
