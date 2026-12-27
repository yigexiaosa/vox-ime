#include "WeaselTSF.h"
#include <windows.h>
#include <msctf.h>
#include <richedit.h>
#include <atlbase.h>
#include <bcrypt.h>
#include <cstdio>
#include <optional>
#include <string>
#include <thread>
#include <stdexcept>
#include <vector>
#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "oleaut32.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "user32.lib")

HINSTANCE g_hInst = GetModuleHandleW(nullptr);

namespace {
constexpr wchar_t kValue[] = L"VoiceBridgeToken";

constexpr UINT kFocusPassword = WM_APP + 1;
constexpr UINT kDone = WM_APP + 2;
constexpr UINT kFocusEditor = WM_APP + 3;
bool serving = false;
HWND editor, password, top;
std::string reply;

void Require(bool passed, const char* message) {
  if (!passed) throw std::runtime_error(message);
}
void Check(HRESULT hr, const char* stage) {
  if (FAILED(hr)) {
    std::printf("%s HRESULT %08lx\n", stage, hr);
    throw std::runtime_error(stage);
  }
}
struct TestToken {
  CRegKey key;
  std::string token;
  std::wstring value;
  TestToken() {
    Require(key.Open(HKEY_CURRENT_USER, L"Software\\Rime\\Weasel", KEY_QUERY_VALUE | KEY_SET_VALUE) == ERROR_SUCCESS, "registry");
    Require(RegQueryValueExW(key, kValue, nullptr, nullptr, nullptr, nullptr) == ERROR_FILE_NOT_FOUND,
            "Stop the voice client before testing to preserve its active session");
    UCHAR random[32];
    Require(BCryptGenRandom(nullptr, random, sizeof(random), BCRYPT_USE_SYSTEM_PREFERRED_RNG) == 0, "random");
    for (auto byte : random) {
      token += "0123456789abcdef"[byte >> 4];
      token += "0123456789abcdef"[byte & 15];
    }
    value.assign(token.begin(), token.end());
    Require(key.SetStringValue(kValue, value.c_str()) == ERROR_SUCCESS, "set test token");
  }
  ~TestToken() {
    wchar_t current[65]{};
    ULONG n = _countof(current);
    if (key.QueryStringValue(kValue, current, &n) == ERROR_SUCCESS && value == current) key.DeleteValue(kValue);
  }
};

struct ClipboardCheck {
  const DWORD sequence = GetClipboardSequenceNumber();
  bool Unchanged() const { return sequence && sequence == GetClipboardSequenceNumber(); }
};

LRESULT CALLBACK Proc(HWND window, UINT message, WPARAM w, LPARAM l) {
  if (message == WM_COPYDATA) {
    auto packet = reinterpret_cast<COPYDATASTRUCT*>(l);
    if (!packet || packet->dwData != 0x43494d45 || packet->cbData > 262144) return FALSE;
    reply.assign(static_cast<const char*>(packet->lpData), packet->cbData);
    return TRUE;
  }
  if (message == kFocusPassword) { SetFocus(password); return GetFocus() == password; }
  if (message == kDone) { PostQuitMessage(0); return 0; }
  if (message == kFocusEditor) { SetFocus(editor); return GetFocus() == editor; }
  if (message == WM_CLOSE) {
    if (serving && window == top) {
      DestroyWindow(window);
      PostQuitMessage(0);
    }
    return 0;
  }
  return DefWindowProcW(window, message, w, l);
}

void Run(DWORD ui, const std::string& token, const ClipboardCheck& clipboard) {
  std::wstring title = L"tid:" + std::to_wstring(ui);
  HWND bridge = FindWindowExW(HWND_MESSAGE, nullptr, L"CrossImeWeaselBridge", title.c_str());
  Require(bridge && GetWindowThreadProcessId(bridge, nullptr) == ui, "test bridge not loaded");
  HWND receiver = CreateWindowW(L"CrossImeTest", L"", 0, 0,0,0,0, HWND_MESSAGE, nullptr, GetModuleHandle(nullptr), nullptr);
  Require(receiver != nullptr, "receiver");
  auto send = [&](std::string cmd, std::string payload = "", std::string error = "") {
    std::string request = (error == "unauthorized" ? std::string(64, 'x') : token) + "\n" + cmd + "\n" + payload;
    COPYDATASTRUCT data{0x43494d45, static_cast<DWORD>(request.size()), request.data()};
    reply.clear();
    DWORD_PTR result = 0;
    Require(SendMessageTimeoutW(bridge, WM_COPYDATA, reinterpret_cast<WPARAM>(receiver),
            reinterpret_cast<LPARAM>(&data), SMTO_ABORTIFHUNG, 3000, &result) && result, "bridge timeout");
    std::printf("%s %s\n", cmd.c_str(), reply.c_str());
    std::fflush(stdout);
    auto expected = error.empty() ? "\"ok\":true" : "\"ok\":false";
    Require(reply.find(expected) != std::string::npos, "unexpected status");
    if (!error.empty() && error != "denied") Require(reply.find("\"error\":\"" + error + "\"") != std::string::npos, "wrong rejection");
  };
  auto textIs = [](const wchar_t* expected) {
    wchar_t buffer[512]{};
    SendMessageW(editor, WM_GETTEXT, _countof(buffer), reinterpret_cast<LPARAM>(buffer));
    if (wcscmp(buffer, expected)) {
      std::printf("Expected %zu UTF-16 units, received %zu, focus %lu\n", wcslen(expected),
                  wcslen(buffer), HandleToULong(GetForegroundWindow()));
      throw std::runtime_error("unexpected editor content");
    }
  };
  send("PING", "", "unauthorized");
  send("PING");
  Require(reply.find("\"protocol\":1") != std::string::npos, "protocol");
  send("UPDATE_PREEDIT", "实时语音预览"); textIs(L"实时语音预览");
  send("UPDATE_PREEDIT", "实时语音预览已更新"); textIs(L"实时语音预览已更新");
  send("COMMIT", "最终原生定稿。"); textIs(L"最终原生定稿。");
  Require(clipboard.Unchanged(), "clipboard changed");
  SendMessageW(editor, EM_SETSEL, 2, 6);
  send("GET_CONTEXT");
  Require(reply.find(R"("selected_text":"\u539f\u751f\u5b9a\u7a3f")") != std::string::npos &&
          reply.find(R"("before_cursor":"\u6700\u7ec8")") != std::string::npos &&
          reply.find("\"password\":false") != std::string::npos && reply.find("\"has_pos\":true") != std::string::npos, "context");
  send("UPDATE_PREEDIT", "不应覆盖", "has_selection"); textIs(L"最终原生定稿。");
  send("COMMIT", "TSF改写"); textIs(L"最终TSF改写。");
  const auto end = SendMessageW(editor, WM_GETTEXTLENGTH, 0, 0);
  SendMessageW(editor, EM_SETSEL, end, end);
  auto replace = [&](std::string expected, std::string raw, std::string error = "") {
    send("REPLACE_LAST", std::to_string(expected.size()) + "\n" + expected + raw, error);
    textIs(L"最终原稿内容。");
  };
  replace("TSF改写。", "原稿内容。");
  replace("不存在", "X", "mismatch");
  send("UPDATE_PREEDIT", "要取消的内容"); textIs(L"最终原稿内容。要取消的内容");
  send("CANCEL"); textIs(L"最终原稿内容。");
  Require(SendMessageW(top, kFocusPassword, 0, 0) != 0, "password focus");
  send("GET_CONTEXT", "", "denied");
  Require(reply.find("selected_text") == std::string::npos && reply.find("before_cursor") == std::string::npos, "sensitive output");
  Require(clipboard.Unchanged(), "clipboard changed");
  DestroyWindow(receiver);
}
}  // namespace

int main(int argc, char** argv) {
  serving = argc == 2 && !strcmp(argv[1], "--serve");
  if (argc > 1 && !serving) return 2;
  if (FAILED(CoInitialize(nullptr))) return 2;
  HWND previous = GetForegroundWindow();
  int code = 1;
  CComPtr<ITfThreadMgr> manager;
  CComPtr<WeaselTSF> host;
  TfClientId threadId = TF_CLIENTID_NULL;

  try {
    std::optional<TestToken> key;
    if (!serving) key.emplace();
    HINSTANCE instance = GetModuleHandle(nullptr);
    WNDCLASSW wc{};
    wc.hInstance = instance; wc.lpfnWndProc = Proc; wc.lpszClassName = L"CrossImeTest";
    Require(RegisterClassW(&wc) && LoadLibraryW(L"Msftedit.dll"), "window class");
    Check(manager.CoCreateInstance(CLSID_TF_ThreadMgr), "thread manager");
    CComQIPtr<ITfThreadMgrEx> managerEx(manager);
    Require(managerEx != nullptr, "ITfThreadMgrEx");
    Check(managerEx->ActivateEx(&threadId, TF_TMAE_NOACTIVATETIP), "isolated thread activate");
    top = CreateWindowW(wc.lpszClassName,L"Cross-IME TSF test",WS_OVERLAPPEDWINDOW,
                        CW_USEDEFAULT,CW_USEDEFAULT,560,230,nullptr,nullptr,instance,nullptr);
    editor = CreateWindowW(MSFTEDIT_CLASS,L"",WS_VISIBLE|WS_CHILD|ES_MULTILINE,10,10,500,100,top,nullptr,instance,nullptr);
    password = CreateWindowW(L"Edit",L"test-only",WS_VISIBLE|WS_CHILD|ES_PASSWORD,10,120,500,25,top,nullptr,instance,nullptr);
    Require(top && editor && password, "create editor");
    SendMessageW(editor, EM_SETEDITSTYLE, SES_USECTF, SES_USECTF);
    ShowWindow(top, SW_SHOW); SetForegroundWindow(top); SetFocus(editor); UpdateWindow(top);
    // Windows can still terminate compositions while processing the initial focus notifications.
    const ULONGLONG deadline = GetTickCount64() + 150;
    MSG startup{};
    for (;;) {
      while (PeekMessageW(&startup, nullptr, 0, 0, PM_REMOVE)) {
        TranslateMessage(&startup);
        DispatchMessageW(&startup);
      }
      const ULONGLONG now = GetTickCount64();
      if (now >= deadline) break;
      MsgWaitForMultipleObjectsEx(0, nullptr, static_cast<DWORD>(deadline - now), QS_ALLINPUT, MWMO_INPUTAVAILABLE);
    }
    Require(GetForegroundWindow() == top && GetFocus() == editor, "foreground");
    com_ptr<ITfDocumentMgr> document;
    com_ptr<ITfContext> context;
    Check(manager->GetFocus(&document), "focused document");
    Require(document != nullptr, "RichEdit has no TSF document");
    Check(document->GetTop(&context), "focused context");
    Require(context != nullptr, "RichEdit has no TSF context");
    host.Attach(new WeaselTSF(manager, threadId));
    host->_voiceBridge.Init(host);
    ClipboardCheck clipboard;
    DWORD ui = GetCurrentThreadId();
    std::thread client;
    if (serving) {
      std::printf("READY %lu %lu %lu %lu %lu\n", HandleToULong(top), HandleToULong(editor),
                  HandleToULong(password), GetCurrentProcessId(), ui);
      std::fflush(stdout);
    } else {
      client = std::thread([&] {
        try { Run(ui, key->token, clipboard); code = 0; }
        catch (const std::exception& e) { std::printf("FAIL %s\n", e.what()); }
        PostMessageW(top,kDone,0,0);
      });
    }
    MSG msg{};
    while (GetMessageW(&msg,nullptr,0,0)>0) {
      TranslateMessage(&msg); DispatchMessageW(&msg);
    }
    if (client.joinable()) client.join();
    if (serving) code = 0;
  } catch (const std::exception& e) { std::printf("FAIL %s\n", e.what()); }
  if (host) host->_voiceBridge.Uninit();
  host.Release();
  if (IsWindow(top)) DestroyWindow(top);
  if (manager && threadId != TF_CLIENTID_NULL) manager->Deactivate();
  manager.Release();
  if (IsWindow(previous) && !GetForegroundWindow()) SetForegroundWindow(previous);
  CoUninitialize();
  if (!serving && !code) std::puts("12 bridge checks passed");
  return code;
}
