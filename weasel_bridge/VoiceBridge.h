#pragma once
#include "stdafx.h"

class WeaselTSF;
class VoiceEditSession;

class VoiceBridge {
 public:
  void Init(WeaselTSF* tsf) noexcept;
  void Uninit() noexcept;
  void Cancel() noexcept;
  bool OnCompositionTerminated(ITfComposition* composition);

 private:
  friend class VoiceEditSession;
  static LRESULT CALLBACK WindowProc(HWND, UINT, WPARAM, LPARAM);
  std::string Dispatch(const COPYDATASTRUCT& data);
  std::string Request(ITfContext* context, const std::string& command,
                      const std::string& payload);
  std::string Edit(ITfContext* context, TfEditCookie cookie,
                   const std::string& command, const std::string& payload);
  std::string Finish(TfEditCookie cookie, const std::wstring& text, bool cancel);
  com_ptr<ITfContext> FocusedContext() const;

  WeaselTSF* tsf_ = nullptr;
  HWND hwnd_ = nullptr;
  com_ptr<ITfComposition> composition_;
  com_ptr<ITfContext> context_;
  unsigned long long generation_ = 0;
  bool busy_ = false;
  bool terminated_ = false;
};
