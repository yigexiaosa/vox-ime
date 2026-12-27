#pragma once
#include <windows.h>
#include <ole2.h>
#include <msctf.h>
#include <atlbase.h>
#include <atlcomcli.h>
#include <algorithm>
#include <string>

template <typename Interface>
using com_ptr = CComPtr<Interface>;
extern HINSTANCE g_hInst;
