/*
 * macrun: Apple Event descriptor manager for Darling's AE.framework.
 *
 * An original implementation written from Apple's public AEDataModel /
 * AEObjects documentation. Descriptors hold real data, so apps can build
 * lists, records, Apple events and object specifiers and read them back.
 * Sending an event to another process is not possible under Darling, so
 * AESendMessage reports that the target isn't running.
 *
 * Storage: AEDesc.dataHandle points at a struct macrun_aedata whose first
 * member is the data pointer, so code that dereferences the handle (old
 * Carbon style) still finds the bytes of a plain descriptor.
 */
#include <AE/AE.h>
#include <CoreFoundation/CoreFoundation.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stdint.h>
#include <math.h>

static int verbose = 0;
__attribute__((constructor)) static void initme(void) {
	verbose = getenv("STUB_VERBOSE") != NULL;
}

#define FCC(a, b, c, d) ((DescType)(((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | ((uint32_t)(c) << 8) | (uint32_t)(d)))

/* descriptor types (public four-char codes) */
#define T_NULL      FCC('n','u','l','l')
#define T_LIST      FCC('l','i','s','t')
#define T_RECORD    FCC('r','e','c','o')
#define T_EVENT     FCC('a','e','v','t')
#define T_WILD      FCC('*','*','*','*')
#define T_BOOLEAN   FCC('b','o','o','l')
#define T_TRUE      FCC('t','r','u','e')
#define T_FALSE     FCC('f','a','l','s')
#define T_SINT16    FCC('s','h','o','r')
#define T_SINT32    FCC('l','o','n','g')
#define T_SINT64    FCC('c','o','m','p')
#define T_UINT16    FCC('u','s','h','r')
#define T_UINT32    FCC('m','a','g','n')
#define T_UINT64    FCC('u','c','o','m')
#define T_FLOAT32   FCC('s','i','n','g')
#define T_FLOAT64   FCC('d','o','u','b')
#define T_CHAR      FCC('T','E','X','T')
#define T_UTF8      FCC('u','t','f','8')
#define T_UTF16     FCC('u','t','x','t')
#define T_ENUM      FCC('e','n','u','m')
#define T_TYPE      FCC('t','y','p','e')
#define T_KEYWORD   FCC('k','e','y','w')
#define T_OBJSPEC   FCC('o','b','j',' ')

/* attributes and object-specifier keys */
#define K_EVCLASS   FCC('e','v','c','l')
#define K_EVID      FCC('e','v','i','d')
#define K_ADDRESS   FCC('a','d','d','r')
#define K_RETURNID  FCC('r','t','i','d')
#define K_TRANSID   FCC('t','r','a','n')
#define K_WANT      FCC('w','a','n','t')
#define K_FROM      FCC('f','r','o','m')
#define K_FORM      FCC('f','o','r','m')
#define K_SELD      FCC('s','e','l','d')

/* error codes (MacErrors.h) */
#define E_COERCION      (-1700)
#define E_WRONGTYPE     (-1703)
#define E_NOTRECORD     (-1707)
#define E_BADLISTITEM   (-1704)
#define E_DESCNOTFOUND  (-1701)
#define E_MEMFULL       (-108)
#define E_PARAM         (-50)
#define E_PROCNOTFOUND  (-600)

enum { KIND_PLAIN = 0, KIND_LIST, KIND_RECORD };

typedef struct macrun_item {
	AEKeyword key;   /* 0 for list items */
	AEDesc desc;
} macrun_item;

typedef struct macrun_aedata {
	Ptr data;                 /* must stay first: handle-style access */
	Size size;
	int kind;
	macrun_item* items;       /* list items or record parameters */
	CFIndex count, cap;
	macrun_item* attrs;       /* Apple event attributes */
	CFIndex acount, acap;
} macrun_aedata;

static macrun_aedata* ae_store(const AEDesc* d) {
	return d ? (macrun_aedata*) d->dataHandle : NULL;
}

static void ae_null(AEDesc* d) {
	d->descriptorType = T_NULL;
	d->dataHandle = NULL;
}

static macrun_aedata* ae_alloc(int kind) {
	return (macrun_aedata*) calloc(1, sizeof(macrun_aedata));
}

static OSErr ae_make_plain(DescType type, const void* p, Size n, AEDesc* out) {
	macrun_aedata* s = ae_alloc(KIND_PLAIN);
	if (!s) return E_MEMFULL;
	if (n > 0) {
		s->data = (Ptr) malloc(n);
		if (!s->data) { free(s); return E_MEMFULL; }
		if (p) memcpy(s->data, p, n); else memset(s->data, 0, n);
	}
	s->size = n < 0 ? 0 : n;
	s->kind = KIND_PLAIN;
	out->descriptorType = type;
	out->dataHandle = (AEDataStorage) s;
	return noErr;
}

OSErr AEDisposeDesc(AEDesc* theAEDesc);
OSErr AEDuplicateDesc(const AEDesc* theAEDesc, AEDesc* result);

static void ae_free_items(macrun_item* items, CFIndex n) {
	for (CFIndex i = 0; i < n; i++)
		AEDisposeDesc(&items[i].desc);
	free(items);
}

static OSErr ae_append(macrun_item** items, CFIndex* count, CFIndex* cap, AEKeyword key, const AEDesc* d) {
	if (*count == *cap) {
		CFIndex nc = *cap ? *cap * 2 : 4;
		macrun_item* ni = (macrun_item*) realloc(*items, nc * sizeof(macrun_item));
		if (!ni) return E_MEMFULL;
		*items = ni; *cap = nc;
	}
	macrun_item* it = &(*items)[*count];
	it->key = key;
	OSErr e = AEDuplicateDesc(d, &it->desc);
	if (e == noErr) (*count)++;
	return e;
}

/* Put under key: replace an existing entry with the same key, else append. */
static OSErr ae_put_keyed(macrun_item** items, CFIndex* count, CFIndex* cap, AEKeyword key, const AEDesc* d) {
	for (CFIndex i = 0; i < *count; i++) {
		if ((*items)[i].key == key) {
			AEDesc copy;
			OSErr e = AEDuplicateDesc(d, &copy);
			if (e) return e;
			AEDisposeDesc(&(*items)[i].desc);
			(*items)[i].desc = copy;
			return noErr;
		}
	}
	return ae_append(items, count, cap, key, d);
}

static macrun_item* ae_find(macrun_item* items, CFIndex count, AEKeyword key) {
	for (CFIndex i = 0; i < count; i++)
		if (items[i].key == key) return &items[i];
	return NULL;
}

/* ---- basic descriptors ---- */

void AEInitializeDesc(AEDesc* desc) {
	if (desc) ae_null(desc);
}

OSErr AECreateDesc(DescType typeCode, const void* dataPtr, Size dataSize, AEDesc* result) {
	if (!result) return E_PARAM;
	ae_null(result);
	if (typeCode == T_NULL) return noErr;
	if (typeCode == T_LIST || typeCode == T_RECORD) {
		/* an empty list / record built from no flat data */
		macrun_aedata* s = ae_alloc(0);
		if (!s) return E_MEMFULL;
		s->kind = typeCode == T_LIST ? KIND_LIST : KIND_RECORD;
		result->descriptorType = typeCode;
		result->dataHandle = (AEDataStorage) s;
		return noErr;
	}
	return ae_make_plain(typeCode, dataPtr, dataSize, result);
}

OSErr AEDisposeDesc(AEDesc* theAEDesc) {
	if (!theAEDesc) return noErr;
	macrun_aedata* s = ae_store(theAEDesc);
	if (s) {
		free(s->data);
		ae_free_items(s->items, s->count);
		ae_free_items(s->attrs, s->acount);
		free(s);
	}
	ae_null(theAEDesc);
	return noErr;
}

OSErr AEDuplicateDesc(const AEDesc* src, AEDesc* result) {
	if (!src || !result) return E_PARAM;
	macrun_aedata* s = ae_store(src);
	AEDesc out;
	ae_null(&out);
	if (!s) {
		out.descriptorType = src->descriptorType;
		*result = out;
		return noErr;
	}
	OSErr e = ae_make_plain(src->descriptorType, s->data, s->size, &out);
	if (e) return e;
	macrun_aedata* d = ae_store(&out);
	d->kind = s->kind;
	for (CFIndex i = 0; i < s->count && !e; i++)
		e = ae_append(&d->items, &d->count, &d->cap, s->items[i].key, &s->items[i].desc);
	for (CFIndex i = 0; i < s->acount && !e; i++)
		e = ae_append(&d->attrs, &d->acount, &d->acap, s->attrs[i].key, &s->attrs[i].desc);
	if (e) { AEDisposeDesc(&out); return e; }
	*result = out;
	return noErr;
}

Size AEGetDescDataSize(const AEDesc* theAEDesc) {
	macrun_aedata* s = ae_store(theAEDesc);
	return s ? s->size : 0;
}

OSErr AEGetDescData(const AEDesc* theAEDesc, void* dataPtr, Size maximumSize) {
	macrun_aedata* s = ae_store(theAEDesc);
	if (!s || !dataPtr || maximumSize <= 0) return noErr;
	memcpy(dataPtr, s->data, s->size < maximumSize ? s->size : maximumSize);
	return noErr;
}

OSErr AEReplaceDescData(DescType typeOfData, const void* dataPtr, Size dataSize, AEDesc* theAEDesc) {
	if (!theAEDesc) return E_PARAM;
	AEDesc fresh;
	OSErr e = AECreateDesc(typeOfData, dataPtr, dataSize, &fresh);
	if (e) return e;
	AEDisposeDesc(theAEDesc);
	*theAEDesc = fresh;
	return noErr;
}

Boolean AECheckIsRecord(const AEDesc* theDesc) {
	macrun_aedata* s = ae_store(theDesc);
	return s && s->kind == KIND_RECORD;
}

/* ---- coercion ---- */

static int ae_is_numeric(DescType t) {
	return t == T_SINT16 || t == T_SINT32 || t == T_SINT64 || t == T_UINT16 || t == T_UINT32
		|| t == T_UINT64 || t == T_FLOAT32 || t == T_FLOAT64 || t == T_BOOLEAN || t == T_TRUE || t == T_FALSE;
}

static int ae_is_text(DescType t) {
	return t == T_CHAR || t == T_UTF8 || t == T_UTF16;
}

static int ae_read_number(DescType t, const void* p, Size n, double* out) {
	switch (t) {
	case T_TRUE: *out = 1; return 1;
	case T_FALSE: *out = 0; return 1;
	case T_BOOLEAN: if (n < 1) return 0; *out = *(const uint8_t*) p ? 1 : 0; return 1;
	case T_SINT16: if (n < 2) return 0; *out = *(const int16_t*) p; return 1;
	case T_UINT16: if (n < 2) return 0; *out = *(const uint16_t*) p; return 1;
	case T_SINT32: if (n < 4) return 0; *out = *(const int32_t*) p; return 1;
	case T_UINT32: if (n < 4) return 0; *out = *(const uint32_t*) p; return 1;
	case T_SINT64: if (n < 8) return 0; *out = (double) *(const int64_t*) p; return 1;
	case T_UINT64: if (n < 8) return 0; *out = (double) *(const uint64_t*) p; return 1;
	case T_FLOAT32: if (n < 4) return 0; *out = *(const float*) p; return 1;
	case T_FLOAT64: if (n < 8) return 0; *out = *(const double*) p; return 1;
	}
	return 0;
}

static OSErr ae_write_number(double v, DescType to, AEDesc* result) {
	union { int16_t s16; uint16_t u16; int32_t s32; uint32_t u32; int64_t s64; uint64_t u64; float f; double d; uint8_t b; } u;
	Size n;
	switch (to) {
	case T_BOOLEAN: if (v != 0 && v != 1) return E_COERCION; u.b = v != 0; n = 1; break;
	case T_SINT16: if (v != floor(v) || v < INT16_MIN || v > INT16_MAX) return E_COERCION; u.s16 = (int16_t) v; n = 2; break;
	case T_UINT16: if (v != floor(v) || v < 0 || v > UINT16_MAX) return E_COERCION; u.u16 = (uint16_t) v; n = 2; break;
	case T_SINT32: if (v != floor(v) || v < INT32_MIN || v > INT32_MAX) return E_COERCION; u.s32 = (int32_t) v; n = 4; break;
	case T_UINT32: if (v != floor(v) || v < 0 || v > UINT32_MAX) return E_COERCION; u.u32 = (uint32_t) v; n = 4; break;
	case T_SINT64: if (v != floor(v)) return E_COERCION; u.s64 = (int64_t) v; n = 8; break;
	case T_UINT64: if (v != floor(v) || v < 0) return E_COERCION; u.u64 = (uint64_t) v; n = 8; break;
	case T_FLOAT32: u.f = (float) v; n = 4; break;
	case T_FLOAT64: u.d = v; n = 8; break;
	default: return E_COERCION;
	}
	return AECreateDesc(to, &u, n, result);
}

/* UTF-16 (host order) <-> UTF-8 through CoreFoundation */
static OSErr ae_text_convert(DescType from, const void* p, Size n, DescType to, AEDesc* result) {
	CFStringEncoding fe = from == T_UTF16 ? kCFStringEncodingUnicode : (from == T_UTF8 ? kCFStringEncodingUTF8 : kCFStringEncodingMacRoman);
	CFStringEncoding te = to == T_UTF16 ? kCFStringEncodingUnicode : (to == T_UTF8 ? kCFStringEncodingUTF8 : kCFStringEncodingMacRoman);
	CFStringRef str = CFStringCreateWithBytes(NULL, (const UInt8*) p, n, fe, false);
	if (!str) return E_COERCION;
	CFIndex len = CFStringGetLength(str), used = 0;
	CFStringGetBytes(str, CFRangeMake(0, len), te, '?', false, NULL, 0, &used);
	UInt8* buf = (UInt8*) malloc(used ? used : 1);
	if (!buf) { CFRelease(str); return E_MEMFULL; }
	CFStringGetBytes(str, CFRangeMake(0, len), te, '?', false, buf, used, &used);
	CFRelease(str);
	OSErr e = AECreateDesc(to, buf, used, result);
	free(buf);
	return e;
}

static OSErr ae_number_to_text(double v, DescType to, AEDesc* result) {
	char tmp[64];
	if (v == floor(v) && fabs(v) < 1e15) snprintf(tmp, sizeof tmp, "%.0f", v);
	else snprintf(tmp, sizeof tmp, "%.15g", v);
	return ae_text_convert(T_UTF8, tmp, (Size) strlen(tmp), to, result);
}

static OSErr ae_text_to_number(DescType from, const void* p, Size n, DescType to, AEDesc* result) {
	AEDesc utf8;
	OSErr e = ae_text_convert(from, p, n, T_UTF8, &utf8);
	if (e) return e;
	macrun_aedata* s = ae_store(&utf8);
	char tmp[128];
	Size len = s && s->size < (Size) sizeof tmp - 1 ? s->size : 0;
	if (len) memcpy(tmp, s->data, len);
	tmp[len] = 0;
	AEDisposeDesc(&utf8);
	char* end = NULL;
	double v = strtod(tmp, &end);
	if (!len || end == tmp) return E_COERCION;
	while (*end == ' ') end++;
	if (*end) return E_COERCION;
	return ae_write_number(v, to, result);
}

OSErr AECoercePtr(DescType typeCode, const void* dataPtr, Size dataSize, DescType toType, AEDesc* result) {
	if (!result) return E_PARAM;
	ae_null(result);
	if (toType == typeCode || toType == T_WILD)
		return AECreateDesc(typeCode, dataPtr, dataSize, result);
	double v;
	if (ae_is_numeric(typeCode) && ae_read_number(typeCode, dataPtr, dataSize, &v)) {
		if (toType == T_TRUE || toType == T_FALSE) return E_COERCION;
		if (ae_is_numeric(toType)) return ae_write_number(v, toType, result);
		if (ae_is_text(toType)) return ae_number_to_text(v, toType, result);
		return E_COERCION;
	}
	if (ae_is_text(typeCode)) {
		if (ae_is_text(toType)) return ae_text_convert(typeCode, dataPtr, dataSize, toType, result);
		if (ae_is_numeric(toType)) return ae_text_to_number(typeCode, dataPtr, dataSize, toType, result);
		return E_COERCION;
	}
	/* four-char-code flavours are interchangeable */
	if ((typeCode == T_ENUM || typeCode == T_TYPE || typeCode == T_KEYWORD)
		&& (toType == T_ENUM || toType == T_TYPE || toType == T_KEYWORD) && dataSize == 4)
		return AECreateDesc(toType, dataPtr, dataSize, result);
	if (toType == T_LIST) {
		AEDesc item;
		OSErr e = AECreateDesc(typeCode, dataPtr, dataSize, &item);
		if (e) return e;
		AEDesc list;
		AECreateDesc(T_LIST, NULL, 0, &list);
		macrun_aedata* l = ae_store(&list);
		e = ae_append(&l->items, &l->count, &l->cap, 0, &item);
		AEDisposeDesc(&item);
		if (e) { AEDisposeDesc(&list); return e; }
		*result = list;
		return noErr;
	}
	return E_COERCION;
}

OSErr AECoerceDesc(const AEDesc* theAEDesc, DescType toType, AEDesc* result) {
	if (!theAEDesc || !result) return E_PARAM;
	macrun_aedata* s = ae_store(theAEDesc);
	if (theAEDesc->descriptorType == toType || toType == T_WILD)
		return AEDuplicateDesc(theAEDesc, result);
	if (s && s->kind != KIND_PLAIN) {
		/* structured descriptors: a record can be relabelled as another
		   record-shaped type (e.g. 'reco' <-> 'obj '); a one-item list
		   coerces through its item. */
		if (s->kind == KIND_RECORD && toType != T_LIST) {
			OSErr e = AEDuplicateDesc(theAEDesc, result);
			if (e == noErr) result->descriptorType = toType;
			return e;
		}
		if (s->kind == KIND_LIST && s->count == 1)
			return AECoerceDesc(&s->items[0].desc, toType, result);
		ae_null(result);
		return E_COERCION;
	}
	return AECoercePtr(theAEDesc->descriptorType, s ? s->data : NULL, s ? s->size : 0, toType, result);
}

/* ---- lists and records ---- */

OSErr AECreateList(const void* factoringPtr, Size factoredSize, Boolean isRecord, AEDescList* resultList) {
	if (!resultList) return E_PARAM;
	return AECreateDesc(isRecord ? T_RECORD : T_LIST, NULL, 0, resultList);
}

static macrun_aedata* ae_container(const AEDesc* d) {
	macrun_aedata* s = ae_store(d);
	return (s && s->kind != KIND_PLAIN) ? s : NULL;
}

OSErr AECountItems(const AEDescList* theAEDescList, long* theCount) {
	if (!theCount) return E_PARAM;
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s) { *theCount = 0; return E_WRONGTYPE; }
	*theCount = (long) s->count;
	return noErr;
}

OSErr AEPutDesc(AEDescList* theAEDescList, long index, const AEDesc* theAEDesc) {
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s || !theAEDesc) return E_WRONGTYPE;
	if (index == 0 || index > s->count)
		return ae_append(&s->items, &s->count, &s->cap, 0, theAEDesc);
	if (index < 0) return E_BADLISTITEM;
	AEDesc copy;
	OSErr e = AEDuplicateDesc(theAEDesc, &copy);
	if (e) return e;
	AEDisposeDesc(&s->items[index - 1].desc);
	s->items[index - 1].desc = copy;
	return noErr;
}

OSErr AEPutPtr(AEDescList* theAEDescList, long index, DescType typeCode, const void* dataPtr, Size dataSize) {
	AEDesc tmp;
	OSErr e = AECreateDesc(typeCode, dataPtr, dataSize, &tmp);
	if (e) return e;
	e = AEPutDesc(theAEDescList, index, &tmp);
	AEDisposeDesc(&tmp);
	return e;
}

OSErr AEGetNthDesc(const AEDescList* theAEDescList, long index, DescType desiredType, AEKeyword* theAEKeyword, AEDesc* result) {
	if (!result) return E_PARAM;
	ae_null(result);
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s) return E_WRONGTYPE;
	if (index < 1 || index > s->count) return E_BADLISTITEM;
	macrun_item* it = &s->items[index - 1];
	if (theAEKeyword) *theAEKeyword = it->key ? it->key : T_WILD;
	return AECoerceDesc(&it->desc, desiredType, result);
}

static OSErr ae_copy_out(const AEDesc* d, DescType desiredType, DescType* typeCode, void* dataPtr, Size maximumSize, Size* actualSize) {
	AEDesc c;
	OSErr e = AECoerceDesc(d, desiredType, &c);
	if (e) return e;
	macrun_aedata* s = ae_store(&c);
	Size n = s ? s->size : 0;
	if (typeCode) *typeCode = c.descriptorType;
	if (actualSize) *actualSize = n;
	if (dataPtr && maximumSize > 0 && s)
		memcpy(dataPtr, s->data, n < maximumSize ? n : maximumSize);
	AEDisposeDesc(&c);
	return noErr;
}

OSErr AEGetNthPtr(const AEDescList* theAEDescList, long index, DescType desiredType, AEKeyword* theAEKeyword,
	DescType* typeCode, void* dataPtr, Size maximumSize, Size* actualSize) {
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s) return E_WRONGTYPE;
	if (index < 1 || index > s->count) return E_BADLISTITEM;
	macrun_item* it = &s->items[index - 1];
	if (theAEKeyword) *theAEKeyword = it->key ? it->key : T_WILD;
	return ae_copy_out(&it->desc, desiredType, typeCode, dataPtr, maximumSize, actualSize);
}

OSErr AESizeOfNthItem(const AEDescList* theAEDescList, long index, DescType* typeCode, Size* dataSize) {
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s) return E_WRONGTYPE;
	if (index < 1 || index > s->count) return E_BADLISTITEM;
	if (typeCode) *typeCode = s->items[index - 1].desc.descriptorType;
	if (dataSize) *dataSize = AEGetDescDataSize(&s->items[index - 1].desc);
	return noErr;
}

OSErr AEDeleteItem(AEDescList* theAEDescList, long index) {
	macrun_aedata* s = ae_container(theAEDescList);
	if (!s) return E_WRONGTYPE;
	if (index < 1 || index > s->count) return E_BADLISTITEM;
	AEDisposeDesc(&s->items[index - 1].desc);
	memmove(&s->items[index - 1], &s->items[index], (s->count - index) * sizeof(macrun_item));
	s->count--;
	return noErr;
}

/* keyed access: records and Apple events (parameters) */

OSErr AEPutParamDesc(AppleEvent* theAppleEvent, AEKeyword theAEKeyword, const AEDesc* theAEDesc) {
	macrun_aedata* s = ae_container(theAppleEvent);
	if (!s || s->kind != KIND_RECORD) return E_NOTRECORD;
	if (!theAEDesc) return E_PARAM;
	return ae_put_keyed(&s->items, &s->count, &s->cap, theAEKeyword, theAEDesc);
}

OSErr AEPutParamPtr(AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType typeCode, const void* dataPtr, Size dataSize) {
	AEDesc tmp;
	OSErr e = AECreateDesc(typeCode, dataPtr, dataSize, &tmp);
	if (e) return e;
	e = AEPutParamDesc(theAppleEvent, theAEKeyword, &tmp);
	AEDisposeDesc(&tmp);
	return e;
}

OSErr AEGetParamDesc(const AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType desiredType, AEDesc* result) {
	if (!result) return E_PARAM;
	ae_null(result);
	macrun_aedata* s = ae_container(theAppleEvent);
	if (!s || s->kind != KIND_RECORD) return E_NOTRECORD;
	macrun_item* it = ae_find(s->items, s->count, theAEKeyword);
	if (!it) return E_DESCNOTFOUND;
	return AECoerceDesc(&it->desc, desiredType, result);
}

OSErr AEGetParamPtr(const AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType desiredType,
	DescType* actualType, void* dataPtr, Size maximumSize, Size* actualSize) {
	macrun_aedata* s = ae_container(theAppleEvent);
	if (!s || s->kind != KIND_RECORD) return E_NOTRECORD;
	macrun_item* it = ae_find(s->items, s->count, theAEKeyword);
	if (!it) return E_DESCNOTFOUND;
	return ae_copy_out(&it->desc, desiredType, actualType, dataPtr, maximumSize, actualSize);
}

OSErr AESizeOfParam(const AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType* typeCode, Size* dataSize) {
	macrun_aedata* s = ae_container(theAppleEvent);
	if (!s || s->kind != KIND_RECORD) return E_NOTRECORD;
	macrun_item* it = ae_find(s->items, s->count, theAEKeyword);
	if (!it) return E_DESCNOTFOUND;
	if (typeCode) *typeCode = it->desc.descriptorType;
	if (dataSize) *dataSize = AEGetDescDataSize(&it->desc);
	return noErr;
}

OSErr AEDeleteParam(AppleEvent* theAppleEvent, AEKeyword theAEKeyword) {
	macrun_aedata* s = ae_container(theAppleEvent);
	if (!s || s->kind != KIND_RECORD) return E_NOTRECORD;
	for (CFIndex i = 0; i < s->count; i++) {
		if (s->items[i].key == theAEKeyword) {
			AEDisposeDesc(&s->items[i].desc);
			memmove(&s->items[i], &s->items[i + 1], (s->count - i - 1) * sizeof(macrun_item));
			s->count--;
			return noErr;
		}
	}
	return E_DESCNOTFOUND;
}

/* AERecord names for the same operations */
OSErr AEPutKeyDesc(AERecord* r, AEKeyword k, const AEDesc* d) { return AEPutParamDesc(r, k, d); }
OSErr AEPutKeyPtr(AERecord* r, AEKeyword k, DescType t, const void* p, Size n) { return AEPutParamPtr(r, k, t, p, n); }
OSErr AEGetKeyDesc(const AERecord* r, AEKeyword k, DescType t, AEDesc* out) { return AEGetParamDesc(r, k, t, out); }
OSErr AEGetKeyPtr(const AERecord* r, AEKeyword k, DescType t, DescType* at, void* p, Size m, Size* n) { return AEGetParamPtr(r, k, t, at, p, m, n); }
OSErr AESizeOfKeyDesc(const AERecord* r, AEKeyword k, DescType* t, Size* n) { return AESizeOfParam(r, k, t, n); }
OSErr AEDeleteKeyDesc(AERecord* r, AEKeyword k) { return AEDeleteParam(r, k); }

/* ---- Apple events ---- */

static macrun_aedata* ae_event(const AppleEvent* e) {
	macrun_aedata* s = ae_container(e);
	return (s && e->descriptorType == T_EVENT) ? s : NULL;
}

OSErr AEPutAttributeDesc(AppleEvent* theAppleEvent, AEKeyword theAEKeyword, const AEDesc* theAEDesc) {
	macrun_aedata* s = ae_event(theAppleEvent);
	if (!s) return E_WRONGTYPE;
	if (!theAEDesc) return E_PARAM;
	return ae_put_keyed(&s->attrs, &s->acount, &s->acap, theAEKeyword, theAEDesc);
}

OSErr AEPutAttributePtr(AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType typeCode, const void* dataPtr, Size dataSize) {
	AEDesc tmp;
	OSErr e = AECreateDesc(typeCode, dataPtr, dataSize, &tmp);
	if (e) return e;
	e = AEPutAttributeDesc(theAppleEvent, theAEKeyword, &tmp);
	AEDisposeDesc(&tmp);
	return e;
}

OSErr AEGetAttributeDesc(const AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType desiredType, AEDesc* result) {
	if (!result) return E_PARAM;
	ae_null(result);
	macrun_aedata* s = ae_event(theAppleEvent);
	if (!s) return E_WRONGTYPE;
	macrun_item* it = ae_find(s->attrs, s->acount, theAEKeyword);
	if (!it) return E_DESCNOTFOUND;
	return AECoerceDesc(&it->desc, desiredType, result);
}

OSErr AEGetAttributePtr(const AppleEvent* theAppleEvent, AEKeyword theAEKeyword, DescType desiredType,
	DescType* typeCode, void* dataPtr, Size maximumSize, Size* actualSize) {
	macrun_aedata* s = ae_event(theAppleEvent);
	if (!s) return E_WRONGTYPE;
	macrun_item* it = ae_find(s->attrs, s->acount, theAEKeyword);
	if (!it) return E_DESCNOTFOUND;
	return ae_copy_out(&it->desc, desiredType, typeCode, dataPtr, maximumSize, actualSize);
}

OSErr AECreateAppleEvent(AEEventClass theAEEventClass, AEEventID theAEEventID, const AEAddressDesc* target,
	AEReturnID returnID, AETransactionID transactionID, AppleEvent* result) {
	if (!result) return E_PARAM;
	OSErr e = AECreateDesc(T_RECORD, NULL, 0, result);
	if (e) return e;
	result->descriptorType = T_EVENT;
	int32_t rid = returnID, tid = transactionID;
	if (!e) e = AEPutAttributePtr(result, K_EVCLASS, T_TYPE, &theAEEventClass, 4);
	if (!e) e = AEPutAttributePtr(result, K_EVID, T_TYPE, &theAEEventID, 4);
	if (!e && target) e = AEPutAttributeDesc(result, K_ADDRESS, target);
	if (!e) e = AEPutAttributePtr(result, K_RETURNID, T_SINT32, &rid, 4);
	if (!e) e = AEPutAttributePtr(result, K_TRANSID, T_SINT32, &tid, 4);
	if (e) AEDisposeDesc(result);
	return e;
}

/* No inter-process Apple Events under Darling: the target can't be reached. */
OSStatus AESendMessage(const AppleEvent* event, AppleEvent* reply, AESendMode sendMode, long timeOutInTicks) {
	if (verbose) puts("STUB: AESendMessage called (no Apple Event transport)");
	if (reply) ae_null(reply);
	return event ? E_PROCNOTFOUND : E_PARAM;
}

OSErr AESend(const AppleEvent* theAppleEvent, AppleEvent* reply, AESendMode sendMode, SInt16 sendPriority,
	SInt32 timeOutInTicks, void* idleProc, void* filterProc) {
	return (OSErr) AESendMessage(theAppleEvent, reply, sendMode, timeOutInTicks);
}

/* ---- object specifiers (AEObjects) ---- */

OSErr CreateObjSpecifier(DescType desiredClass, AEDesc* theContainer, DescType keyForm, AEDesc* keyData,
	Boolean disposeInputs, AEDesc* objSpecifier) {
	if (!objSpecifier || !keyData) return E_PARAM;
	AEDesc spec, nullDesc;
	ae_null(&nullDesc);
	OSErr e = AECreateDesc(T_RECORD, NULL, 0, &spec);
	if (!e) e = AEPutParamPtr(&spec, K_WANT, T_TYPE, &desiredClass, 4);
	if (!e) e = AEPutParamDesc(&spec, K_FROM, theContainer ? theContainer : &nullDesc);
	if (!e) e = AEPutParamPtr(&spec, K_FORM, T_ENUM, &keyForm, 4);
	if (!e) e = AEPutParamDesc(&spec, K_SELD, keyData);
	if (disposeInputs) {
		if (theContainer) AEDisposeDesc(theContainer);
		AEDisposeDesc(keyData);
	}
	if (e) { AEDisposeDesc(&spec); ae_null(objSpecifier); return e; }
	spec.descriptorType = T_OBJSPEC;
	*objSpecifier = spec;
	return noErr;
}

/* ---- handlers ---- */

OSErr AEInstallEventHandler(
  AEEventClass theAEEventClass,
  AEEventID theAEEventID,
  AEEventHandlerUPP handler,
  SRefCon handlerRefcon,
  Boolean isSysHandler
) {
	if (verbose) puts("STUB: AEInstallEventHandler called");
	return noErr;
}
