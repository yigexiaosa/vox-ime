#pragma once
#include "WeaselTSF.h"

class CEditSession : public ITfEditSession {
 public:
  CEditSession(WeaselTSF* host, ITfContext* context) : _pTextService(host), _pContext(context) {}
  virtual ~CEditSession() = default;
  STDMETHODIMP QueryInterface(REFIID iid, void** out) override {
    if (!out) return E_POINTER;
    *out = nullptr;
    if (iid != IID_IUnknown && iid != IID_ITfEditSession) return E_NOINTERFACE;
    *out = static_cast<ITfEditSession*>(this);
    AddRef();
    return S_OK;
  }
  STDMETHODIMP_(ULONG) AddRef() override { return ++refs_; }
  STDMETHODIMP_(ULONG) Release() override {
    ULONG remaining = --refs_;
    if (!remaining) delete this;
    return remaining;
  }
 protected:
  com_ptr<WeaselTSF> _pTextService;
  com_ptr<ITfContext> _pContext;
 private:
  ULONG refs_ = 1;
};
