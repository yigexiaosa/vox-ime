#pragma once
#include "VoiceBridge.h"

class WeaselTSF : public ITfCompositionSink {
 public:
  WeaselTSF(ITfThreadMgr* manager, TfClientId client) : manager_(manager), client_(client) {}
  STDMETHODIMP QueryInterface(REFIID iid, void** out) override {
    if (!out) return E_POINTER;
    *out = nullptr;
    if (iid != IID_IUnknown && iid != IID_ITfCompositionSink) return E_NOINTERFACE;
    *out = static_cast<ITfCompositionSink*>(this);
    AddRef();
    return S_OK;
  }
  STDMETHODIMP_(ULONG) AddRef() override { return ++refs_; }
  STDMETHODIMP_(ULONG) Release() override {
    ULONG remaining = --refs_;
    if (!remaining) delete this;
    return remaining;
  }
  STDMETHODIMP OnCompositionTerminated(TfEditCookie, ITfComposition* composition) override {
    _voiceBridge.OnCompositionTerminated(composition);
    return S_OK;
  }
  com_ptr<ITfThreadMgr> _GetThreadMgr() const { return manager_; }
  TfClientId _GetClientId() const { return client_; }
  bool _IsKeyboardDisabled() const {
    com_ptr<ITfDocumentMgr> document;
    com_ptr<ITfContext> context;
    if (manager_->GetFocus(&document) != S_OK || !document ||
        document->GetTop(&context) != S_OK || !context) return true;
    CComQIPtr<ITfCompartmentMgr> compartments(context);
    if (!compartments) return true;
    for (const auto& id : {GUID_COMPARTMENT_KEYBOARD_DISABLED, GUID_COMPARTMENT_EMPTYCONTEXT}) {
      com_ptr<ITfCompartment> compartment;
      CComVariant value;
      if (compartments->GetCompartment(id, &compartment) == S_OK && compartment &&
          compartment->GetValue(&value) == S_OK && value.vt == VT_I4 && value.lVal) return true;
    }
    return false;
  }
  // The isolated host has no Rime keyboard session. TSF owns all voice compositions.
  bool _IsComposing() const { return false; }
  void _AbortComposition(bool) {}
  bool _SetCompositionDisplayAttributes(TfEditCookie cookie, ITfContext* context, ITfRange* range) {
    constexpr GUID input = {0x2ac87e79,0x3260,0x4b32,{0x9d,0xea,0xf8,0x39,0x09,0x76,0xc2,0x0b}};
    com_ptr<ITfCategoryMgr> categories;
    com_ptr<ITfProperty> attribute;
    TfGuidAtom atom = 0;
    if (FAILED(categories.CoCreateInstance(CLSID_TF_CategoryMgr)) ||
        FAILED(categories->RegisterGUID(input, &atom)) ||
        context->GetProperty(GUID_PROP_ATTRIBUTE, &attribute) != S_OK || !attribute) return false;
    CComVariant value(static_cast<LONG>(atom));
    return attribute->SetValue(cookie, range, &value) == S_OK;
  }
  VoiceBridge _voiceBridge;
 private:
  ULONG refs_ = 1;
  com_ptr<ITfThreadMgr> manager_;
  TfClientId client_;
};
