#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <limits>
namespace macrun_selector {
inline uint64_t jenkins_lookup8(const uint8_t* k, size_t length, uint64_t level) {
    uint64_t a = level, b = level, c = 0x9e3779b97f4a7c13ull;
    auto mix = [&] {
        a -= b; a -= c; a ^= c >> 43;  b -= c; b -= a; b ^= a << 9;   c -= a; c -= b; c ^= b >> 8;
        a -= b; a -= c; a ^= c >> 38;  b -= c; b -= a; b ^= a << 23;  c -= a; c -= b; c ^= b >> 5;
        a -= b; a -= c; a ^= c >> 35;  b -= c; b -= a; b ^= a << 49;  c -= a; c -= b; c ^= b >> 11;
        a -= b; a -= c; a ^= c >> 12;  b -= c; b -= a; b ^= a << 18;  c -= a; c -= b; c ^= b >> 22;
    };
    size_t pos = 0, rem = length;
    auto le = [&](size_t at, size_t n) { uint64_t v = 0; for (size_t i = 0; i < n; i++) v |= uint64_t(k[at + i]) << (8 * i); return v; };
    while (rem >= 24) { a += le(pos, 8); b += le(pos + 8, 8); c += le(pos + 16, 8); mix(); pos += 24; rem -= 24; }
    c += length;
    a += le(pos, std::min<size_t>(rem, 8));
    if (rem > 8) b += le(pos + 8, std::min<size_t>(rem - 8, 8));
    if (rem > 16) c += le(pos + 16, std::min<size_t>(rem - 16, 7)) << 8;
    mix();
    return c;
}

// Read is checked guest memory, and returns false without changing CPU state.
// Unsafe/unavailable inputs retain the original Python bridge.
template<class Read> bool lookup(Read&& read,uint64_t table,uint64_t pointer,uint64_t& answer) {
    std::array<uint8_t,4097> name{};
    size_t length=0;
    for(;length<name.size();++length){
        if(pointer>UINT64_MAX-length || !read(pointer+length,&name[length],1))return false;
        if(!name[length])break;
    }
    if(length==name.size())return false;
    if(!length){answer=0;return true;}
    uint32_t h[6]{};uint64_t salt{};
    if(table>UINT64_MAX-32 || !read(table,h,24) || !read(table+24,&salt,8))return false;
    const uint64_t capacity=h[1],occupied=h[2],shift=h[3],mask=h[4];
    if(capacity>(1U<<24) || occupied>capacity || shift>64 || mask>=(1U<<24) || (mask&(mask+1)))return false;
    const uint64_t index_bytes=32+1024+mask+1+capacity+4*capacity;
    if(table>UINT64_MAX-index_bytes)return false;
    const auto hash=jenkins_lookup8(name.data(),length,salt);
    uint8_t tab{};uint32_t scramble{};
    if(!read(table+32+1024+(hash&mask),&tab,1) || !read(table+32+uint64_t(tab)*4,&scramble,4))return false;
    const uint64_t index=uint32_t((shift==64?0:hash>>shift)^scramble);
    if(index>=capacity){answer=0;return true;}
    uint8_t check{};
    if(!read(table+32+1024+mask+1+index,&check,1))return false;
    if(check!=uint8_t(((name[0]&7)<<5)|(length&31))){answer=0;return true;}
    int32_t offset{};
    if(!read(table+32+1024+mask+1+capacity+index*4,&offset,4))return false;
    if(!offset){answer=0;return true;}
    const auto distance=offset<0?uint64_t(-int64_t(offset)):uint64_t(offset);
    if((offset<0 && table<distance) || (offset>=0 && table>UINT64_MAX-distance))return false;
    const auto candidate=offset<0?table-distance:table+distance;
    std::array<uint8_t,4097> stored{};
    if(candidate>UINT64_MAX-length || !read(candidate,stored.data(),length+1))return false;
    answer=!std::memcmp(stored.data(),name.data(),length) && !stored[length]?candidate:0;
    return true;
}
} // namespace macrun_selector
