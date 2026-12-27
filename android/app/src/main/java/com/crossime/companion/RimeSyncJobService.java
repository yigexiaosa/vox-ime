package com.crossime.companion;

import android.app.job.*;
import android.content.ComponentName;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import java.io.FileNotFoundException;
import java.net.*;
import java.security.GeneralSecurityException;
import java.text.SimpleDateFormat;
import java.util.*;
import java.util.concurrent.*;

public final class RimeSyncJobService extends JobService {
    private static final int JOB_ID = 8767;
    static final ExecutorService WORKER = Executors.newSingleThreadExecutor();
    private Future<?> running;

    static boolean schedule(Context context, boolean enabled) {
        JobScheduler jobs = context.getSystemService(JobScheduler.class);
        if (!enabled) {
            jobs.cancel(JOB_ID);
            return true;
        }
        if (jobs.getPendingJob(JOB_ID) != null) return true;
        JobInfo job = new JobInfo.Builder(JOB_ID, new ComponentName(context, RimeSyncJobService.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
                .setPeriodic(TimeUnit.HOURS.toMillis(6)).build();
        return jobs.schedule(job) == JobScheduler.RESULT_SUCCESS;
    }

    static boolean synchronize(Context context) {
        SecretPrefs settings = new SecretPrefs(context);
        boolean retry = false;
        String status;
        try {
            var result = settings.sync(context);
            status = "上传 " + result.uploaded.size() + " 份  ·  下载 " + result.downloaded.size()
                    + " 份  ·  未变 " + result.unchanged + " 份";
            if (result.hotwordCount >= 0) status += "\n中枢热词 " + result.hotwordCount + " 个";
            if (!result.downloaded.isEmpty()) status += "\n请在雾凇拼音菜单点「同步」合并新词";
        } catch (WebDavClient.HttpFailure e) {
            status = "服务返回 HTTP " + e.status + (e.status == 401 ? "，请检查密码或中枢令牌" : "");
            retry = e.status >= 500;
        } catch (UnknownHostException | SocketException | SocketTimeoutException e) {
            status = "连接失败，请检查 FlClash 和内网地址";
            retry = true;
        } catch (FileNotFoundException | SecurityException e) {
            status = "请检查目录授权、设备标识，并先在中州韵里同步一次";
        } catch (GeneralSecurityException e) {
            status = "无法读取密钥，请重新填写密码和令牌";
        } catch (IllegalStateException e) {
            status = "请先授权目录并保存 WebDAV 密码";
        } catch (Exception e) {
            status = "同步未完成，请检查网络、服务配置和目录权限";
            retry = true;
        }
        String date = new SimpleDateFormat("MM-dd HH:mm", Locale.CHINA).format(new Date());
        settings.prefs.edit().putString("last_sync_summary", date + "\n" + status).apply();
        return retry;
    }

    @Override public boolean onStartJob(JobParameters params) {
        if (!new SecretPrefs(this).automatic()) return false;
        running = WORKER.submit(() -> {
            boolean retry = synchronize(getApplicationContext());
            if (!Thread.currentThread().isInterrupted()) new Handler(Looper.getMainLooper()).post(() -> {
                if (running != null) { running = null; jobFinished(params, retry); }
            });
        });
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        if (running != null) running.cancel(true);
        running = null;
        return true;
    }
}
