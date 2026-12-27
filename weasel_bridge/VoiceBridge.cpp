#include "stdafx.h"
#include "VoiceBridge.h"
#include "WeaselTSF.h"
#include "EditSession.h"
#include <inputscope.h>
#include <charconv>
#include <string_view>
#include <vector>

namespace {
constexpr GUID kGuidPropInputScope = {0x1713dd5a, 0x68e7, 0x4a5b,
    {0x9a, 0xf6, 0x59, 0x2a, 0x59, 0x5c, 0x77, 0x8d}};
constexpr wchar_t kClass[] = L"CrossImeWeaselBridge";
constexpr ULONG_PTR kMagic = 0x43494d45;
constexpr DWORD kMaximumBytes = 256 * 1024;
constexpr char kOk[] = R"({"ok":true})";

std::string Error(const char* reason) {
  return std::string(R"({"ok":false,"error":")") + reason + "\"}";
}

std::wstring Decode(std::string_view bytes) {
  if (bytes.empty() || bytes.find('\0') != std::string_view::npos) return {};
  int length = static_cast<int>(bytes.size());
  int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(), length, nullptr, 0);
  std::wstring result(n, L'\0');
  if (!n || MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(), length, result.data(), n) != n)
    return {};
  return result;
}

std::string Quote(const std::wstring& text) {
  const char* digits = "0123456789abcdef";
  std::string result = "\"";
  for (wchar_t c : text) {
    if (c >= 32 && c < 127 && c != '"' && c != '\\') {
      result.push_back(static_cast<char>(c));
    } else {
      result += "\\u";
      for (int shift = 12; shift >= 0; shift -= 4)
        result.push_back(digits[(c >> shift) & 15]);
    }
  }
  return result + '"';
}

bool Authorized(std::string_view token) {
  wchar_t stored[257] = {};
  DWORD size = sizeof(stored);
  if (RegGetValueW(HKEY_CURRENT_USER, L"Software\\Rime\\Weasel", L"VoiceBridgeToken",
                   RRF_RT_REG_SZ, nullptr, stored, &size) != ERROR_SUCCESS)
    return false;
  size_t length = wcsnlen_s(stored, _countof(stored));
  unsigned difference = static_cast<unsigned>(length ^ token.size());
  for (size_t i = 0; i < 256; ++i) {
    unsigned byte = i < token.size() ? static_cast<unsigned char>(token[i]) : 0;
    difference |= stored[i] ^ byte;
  }
  SecureZeroMemory(stored, sizeof(stored));
  return length >= 32 && difference == 0;
}

bool PrivateField(ITfContext* ctx, TfEditCookie ec, ITfRange* range) {
  HWND focus = GetFocus();
  wchar_t name[64] = {};
  GetClassNameW(focus, name, _countof(name));
  if ((!_wcsicmp(name, L"Edit") || !_wcsnicmp(name, L"RichEdit", 8)) &&
      (GetWindowLongPtrW(focus, GWL_STYLE) & ES_PASSWORD)) return true;
  com_ptr<ITfReadOnlyProperty> property;
  CComVariant value;
  if (ctx->GetAppProperty(kGuidPropInputScope, &property) != S_OK || !property ||
      property->GetValue(ec, range, &value) != S_OK || value.vt != VT_UNKNOWN || !value.punkVal)
    return false;
  CComQIPtr<ITfInputScope> scope(value.punkVal);
  InputScope* scopes = nullptr;
  UINT count = 0;
  if (!scope || FAILED(scope->GetInputScopes(&scopes, &count))) return true;
  bool sensitive = false;
  for (UINT i = 0; i < count; ++i) {
    if (scopes[i] == IS_PASSWORD || scopes[i] == IS_PRIVATE ||
        scopes[i] == IS_NUMERIC_PIN || scopes[i] == IS_NUMERIC_PASSWORD)
      sensitive = true;
  }
  CoTaskMemFree(scopes);
  return sensitive;
}

bool ReadRangeText(TfEditCookie ec, ITfRange* range, size_t maximum, std::wstring& text) {
  com_ptr<ITfRange> reader;
  if (range->Clone(&reader) != S_OK || !reader) return false;
  text.clear();
  while (text.size() < maximum) {
    wchar_t buffer[512];
    ULONG read = 0;
    ULONG count = static_cast<ULONG>((std::min)(maximum - text.size(), _countof(buffer)));
    if (FAILED(reader->GetText(ec, TF_TF_MOVESTART, buffer, count, &read)) || read > count)
      return false;
    if (read == 0) break;
    text.append(buffer, read);
  }
  return true;
}

bool MoveCaret(ITfContext* ctx, TfEditCookie ec, ITfRange* range) {
  if (range->Collapse(ec, TF_ANCHOR_END) != S_OK) return false;
  TF_SELECTION selection = {range, {TF_AE_NONE, FALSE}};
  return ctx->SetSelection(ec, 1, &selection) == S_OK;
}

std::string GetContextText(ITfContext* ctx, TfEditCookie ec, ITfRange* selection, bool transitory) {
  std::wstring selected, before;
  if (!ReadRangeText(ec, selection, 10001, selected)) {
    if (!transitory) return Error("read_failed");
    selected.clear();
  }
  if (selected.size() > 10000) return Error("selection_too_large");
  // CUAS may expose just the composition buffer, without the surrounding document.
  if (!transitory) {
    com_ptr<ITfRange> previous;
    LONG shifted = 0;
    if (FAILED(selection->Clone(&previous)) || !previous ||
        FAILED(previous->Collapse(ec, TF_ANCHOR_START)) ||
        FAILED(previous->ShiftStart(ec, -300, &shifted, nullptr)) ||
        !ReadRangeText(ec, previous, 300, before)) before.clear();
    if (!before.empty() && IS_LOW_SURROGATE(before.front())) before.erase(0, 1);
  }
  com_ptr<ITfContextView> view;
  RECT rect{};
  BOOL clipped = FALSE;
  HWND hwnd = nullptr;
  bool positioned = false;
  if (ctx->GetActiveView(&view) == S_OK && view) {
    view->GetWnd(&hwnd);
    positioned = selection->Collapse(ec, TF_ANCHOR_END) == S_OK &&
                 view->GetTextExt(ec, selection, &rect, &clipped) == S_OK &&
                 !clipped && rect.bottom > rect.top;
  }
  return std::string(R"({"ok":true,"password":false,"transitory":)") + (transitory ? "true" : "false") +
      ",\"selected_text\":" + Quote(selected) +
      ",\"before_cursor\":" + Quote(before) + ",\"hwnd\":" + std::to_string(HandleToULong(hwnd)) +
      ",\"has_pos\":" + (positioned ? "true" : "false") + ",\"position\":[" +
      std::to_string(rect.left) + "," + std::to_string(rect.bottom) + "]}";
}

std::string ReplaceLast(ITfContext* ctx, TfEditCookie ec, ITfRange* range, std::string_view data) {
  const auto split = data.find('\n');
  if (split == std::string_view::npos || split > 8) return Error("invalid_length");
  size_t length = 0;
  auto parsed = std::from_chars(data.data(), data.data() + split, length);
  data.remove_prefix(split + 1);
  if (parsed.ec != std::errc{} || parsed.ptr != data.data() - 1 || !length || length >= data.size())
    return Error("invalid_length");
  auto expected = Decode(data.substr(0, length));
  auto replacement = Decode(data.substr(length));
  if (expected.empty() || replacement.empty()) return Error("invalid_text");
  LONG distance = -static_cast<LONG>(expected.size()), shifted = 0;
  std::wstring actual;
  com_ptr<ITfRange> previous;
  if (range->Clone(&previous) != S_OK || !previous ||
      FAILED(previous->ShiftStart(ec, distance, &shifted, nullptr)) || shifted != distance ||
      !ReadRangeText(ec, previous, expected.size() + 1, actual) || actual != expected)
    return Error("mismatch");
  if (previous->SetText(ec, 0, replacement.data(), static_cast<LONG>(replacement.size())) != S_OK)
    return Error("write_failed");
  return MoveCaret(ctx, ec, previous) ? kOk : Error("caret_failed");
}
}  // namespace

class VoiceEditSession : public CEditSession {
 public:
  VoiceEditSession(VoiceBridge& bridge, ITfContext* ctx, const std::string& command,
                   const std::string& payload)
      : CEditSession(bridge.tsf_, ctx), bridge_(bridge), generation_(bridge.generation_),
        command_(command), payload_(payload) {}

  STDMETHODIMP DoEditSession(TfEditCookie ec) override {
    try {
      if (generation_ != bridge_.generation_ || !bridge_.tsf_) return E_ABORT;
      result = bridge_.Edit(_pContext, ec, command_, payload_);
      return S_OK;
    } catch (...) {
      return E_FAIL;
    }
  }
  std::string result;
 private:
  VoiceBridge& bridge_;
  unsigned long long generation_;
  std::string command_, payload_;
};

void VoiceBridge::Init(WeaselTSF* tsf) noexcept {
  if (hwnd_ || !tsf) return;
  terminated_ = false;
  WNDCLASSW wc{};
  wc.lpfnWndProc = WindowProc;
  wc.hInstance = g_hInst;
  wc.lpszClassName = kClass;
  if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return;
  wchar_t title[32] = {};
  swprintf_s(title, L"tid:%lu", GetCurrentThreadId());
  tsf_ = tsf;
  hwnd_ = CreateWindowExW(0, kClass, title, 0, 0, 0, 0, 0, HWND_MESSAGE,
                          nullptr, g_hInst, this);
  if (!hwnd_) tsf_ = nullptr;
}

void VoiceBridge::Uninit() noexcept {
  Cancel();
  ++generation_;
  if (hwnd_) DestroyWindow(hwnd_);
  hwnd_ = nullptr;
  tsf_ = nullptr;
  terminated_ = false;
  composition_.Release();
  context_.Release();
}

void VoiceBridge::Cancel() noexcept {
  terminated_ = false;
  ++generation_;
  try {
    if (tsf_ && composition_ && context_) Request(context_, "CANCEL", "");
  } catch (...) {
    // The host can tear down its document before TSF notifies us of focus loss.
  }
}

bool VoiceBridge::OnCompositionTerminated(ITfComposition* composition) {
  if (!composition || composition != composition_.p) return false;
  // Some text stores retain the preview as document text after terminating it.
  terminated_ = true;
  ++generation_;
  composition_.Release();
  context_.Release();
  return true;
}

LRESULT CALLBACK VoiceBridge::WindowProc(HWND hwnd, UINT msg, WPARAM from, LPARAM data) {
  if (msg == WM_NCCREATE) {
    auto create = reinterpret_cast<CREATESTRUCTW*>(data);
    SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(create->lpCreateParams));
  }
  if (msg != WM_COPYDATA) return DefWindowProcW(hwnd, msg, from, data);
  auto bridge = reinterpret_cast<VoiceBridge*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
  auto packet = reinterpret_cast<const COPYDATASTRUCT*>(data);
  HWND reply = reinterpret_cast<HWND>(from);
  if (!bridge || !bridge->tsf_ || bridge->busy_ || !packet || packet->dwData != kMagic ||
      !packet->cbData || packet->cbData > kMaximumBytes || !packet->lpData ||
      !IsWindow(reply) || reply == hwnd) return FALSE;
  com_ptr<WeaselTSF> hold(bridge->tsf_);
  bridge->busy_ = true;
  DWORD_PTR received = 0;
  try {
    std::string response = bridge->Dispatch(*packet);
    COPYDATASTRUCT result{kMagic, static_cast<DWORD>(response.size()), response.data()};
    SendMessageTimeoutW(reply, WM_COPYDATA, reinterpret_cast<WPARAM>(hwnd),
                        reinterpret_cast<LPARAM>(&result), SMTO_ABORTIFHUNG | SMTO_NORMAL,
                        500, &received);
  } catch (...) {
    received = 0;
  }
  bridge->busy_ = false;
  return received != 0;
}

com_ptr<ITfContext> VoiceBridge::FocusedContext() const {
  GUITHREADINFO info{sizeof(GUITHREADINFO)};
  if (!tsf_ || !GetGUIThreadInfo(0, &info) || !info.hwndFocus ||
      GetWindowThreadProcessId(info.hwndFocus, nullptr) != GetCurrentThreadId()) return {};
  auto manager = tsf_->_GetThreadMgr();
  com_ptr<ITfDocumentMgr> doc;
  com_ptr<ITfContext> ctx;
  if (!manager || manager->GetFocus(&doc) != S_OK || !doc || doc->GetTop(&ctx) != S_OK)
    return {};
  return ctx;
}

std::string VoiceBridge::Dispatch(const COPYDATASTRUCT& data) {
  std::string_view bytes(static_cast<const char*>(data.lpData), data.cbData);
  const auto first = bytes.find('\n');
  if (first == bytes.npos || !Authorized(bytes.substr(0, first))) return Error("unauthorized");
  bytes.remove_prefix(first + 1);
  const auto split = bytes.find('\n');
  if (split == bytes.npos) return Error("invalid_command");
  std::string command(bytes.substr(0, split));
  if (command == "PING") {
    return std::string(R"({"ok":true,"protocol":1,"pid":)") + std::to_string(GetCurrentProcessId()) +
           ",\"tid\":" + std::to_string(GetCurrentThreadId()) + ",\"composing\":" +
           (composition_ ? "true" : "false") + "}";
  }
  if (command == "CANCEL") {
    terminated_ = false;
    ++generation_;
    return composition_ && context_ ? Request(context_, command, "") : kOk;
  }
  if (command != "GET_CONTEXT" && command != "UPDATE_PREEDIT" && command != "COMMIT" &&
      command != "REPLACE_LAST") return Error("invalid_command");
  if (command == "GET_CONTEXT") terminated_ = false;
  if (terminated_ && (command == "UPDATE_PREEDIT" || command == "COMMIT"))
    return Error("composition_terminated");
  auto ctx = FocusedContext();
  if (!ctx) return Error("no_focus");
  if (composition_ && context_ != ctx) {
    Cancel();
    if (composition_ || command != "UPDATE_PREEDIT") return Error("context_changed");
  }
  if (command == "UPDATE_PREEDIT" && tsf_->_IsComposing()) tsf_->_AbortComposition(true);
  if (command != "GET_CONTEXT") ++generation_;
  return Request(ctx, command, std::string(bytes.substr(split + 1)));
}

std::string VoiceBridge::Request(ITfContext* ctx, const std::string& command,
                                 const std::string& payload) {
  com_ptr<VoiceEditSession> session;
  session.Attach(new VoiceEditSession(*this, ctx, command, payload));
  DWORD access = command == "GET_CONTEXT" ? TF_ES_READ : TF_ES_READWRITE;
  HRESULT result = E_FAIL;
  HRESULT call = ctx->RequestEditSession(tsf_->_GetClientId(), session, TF_ES_SYNC | access, &result);
  if ((call == TF_E_SYNCHRONOUS || result == TF_E_SYNCHRONOUS) &&
      (command == "UPDATE_PREEDIT" || command == "CANCEL") && tsf_) {
    result = E_FAIL;
    call = ctx->RequestEditSession(tsf_->_GetClientId(), session, TF_ES_ASYNCDONTCARE | access, &result);
    if (SUCCEEDED(call) && result == TF_S_ASYNC) return R"({"ok":true,"pending":true})";
  }
  if (FAILED(call) || FAILED(result) || session->result.empty()) return Error("edit_unavailable");
  return session->result;
}

std::string VoiceBridge::Finish(TfEditCookie ec, const std::wstring& text, bool cancel) {
  auto ctx = context_;
  auto composition = composition_;
  com_ptr<ITfRange> range;
  if (!ctx || !composition || composition->GetRange(&range) != S_OK || !range)
    return Error("no_composition");
  com_ptr<ITfProperty> attribute;
  if (ctx->GetProperty(GUID_PROP_ATTRIBUTE, &attribute) == S_OK && attribute)
    attribute->Clear(ec, range);
  if (range->SetText(ec, 0, text.c_str(), static_cast<LONG>(text.size())) != S_OK)
    return Error("write_failed");
  bool positioned = cancel || MoveCaret(ctx, ec, range);
  // EndComposition may synchronously call OnCompositionTerminated.
  if (composition_ == composition) {
    composition_.Release();
    context_.Release();
    if (FAILED(composition->EndComposition(ec))) return Error("end_failed");
  }
  return positioned ? kOk : Error("caret_failed");
}

std::string VoiceBridge::Edit(ITfContext* ctx, TfEditCookie ec, const std::string& command,
                              const std::string& payload) {
  if (command == "CANCEL") return context_ == ctx && composition_ ? Finish(ec, L"", true) : kOk;
  if (FocusedContext().p != ctx) return Error("context_changed");
  TF_SELECTION selection{};
  ULONG count = 0;
  HRESULT selected = ctx->GetSelection(ec, TF_DEFAULT_SELECTION, 1, &selection, &count);
  com_ptr<ITfRange> range;
  range.Attach(selection.range);
  if (selected != S_OK || count != 1 || !range) return Error("no_selection");
  if (PrivateField(ctx, ec, range)) return R"({"ok":false,"password":true,"error":"password"})";
  TF_STATUS status{};
  if (FAILED(ctx->GetStatus(&status)) || (status.dwDynamicFlags & TF_SD_READONLY) ||
      tsf_->_IsKeyboardDisabled())
    return Error("disabled");
  const bool transitory = (status.dwStaticFlags & TF_SS_TRANSITORY) != 0;
  if (command == "GET_CONTEXT") return GetContextText(ctx, ec, range, transitory);
  BOOL empty = FALSE;
  if (range->IsEmpty(ec, &empty) != S_OK) return Error("invalid_selection");
  if (command == "REPLACE_LAST") {
    if (!empty || composition_ || tsf_->_IsComposing()) return Error("mismatch");
    return ReplaceLast(ctx, ec, range, payload);
  }
  if (tsf_->_IsComposing()) return Error("keyboard_busy");
  auto text = Decode(payload);
  if (text.empty()) return Error("invalid_text");
  if (composition_ && context_ != ctx) return Error("context_changed");
  if (command == "COMMIT" && composition_) return Finish(ec, text, false);
  if (command == "UPDATE_PREEDIT" && !empty && !composition_) return Error("has_selection");
  if (!composition_) {
    CComQIPtr<ITfInsertAtSelection> insert(ctx);
    if (!insert) return Error("no_insert");
    range.Release();
    if (command == "COMMIT") {
      HRESULT inserted = insert->InsertTextAtSelection(ec, 0, text.data(), static_cast<LONG>(text.size()), &range);
      if (SUCCEEDED(inserted))
        return range && MoveCaret(ctx, ec, range) ? kOk : Error("caret_failed");
      // Some controls only accept committed text via a composition.
      range.Release();
    }
    CComQIPtr<ITfContextComposition> composer(ctx);
    if (!composer || insert->InsertTextAtSelection(ec, TF_IAS_QUERYONLY, nullptr, 0, &range) != S_OK || !range ||
        composer->StartComposition(ec, range, tsf_, &composition_) != S_OK || !composition_)
      return Error("start_failed");
    context_ = ctx;
    if (command == "COMMIT") return Finish(ec, text, false);
  }
  range.Release();
  if (composition_->GetRange(&range) != S_OK || !range ||
      range->SetText(ec, 0, text.data(), static_cast<LONG>(text.size())) != S_OK)
    return Error("preedit_failed");
  tsf_->_SetCompositionDisplayAttributes(ec, ctx, range);
  return MoveCaret(ctx, ec, range) ? kOk : Error("caret_failed");
}
