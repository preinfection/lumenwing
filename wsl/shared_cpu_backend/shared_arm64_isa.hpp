#pragma once
#include <cstdint>
#include <initializer_list>
namespace macrun::shared::isa {
// Same explicit keys-off instruction policy as the reviewed existing backend.
// Guest bytes remain intact; only the translator's fetched word changes.
inline std::uint32_t keys_off(std::uint32_t word) {
    constexpr auto nop=0xd503201fU;
    if((word&0xffffc000U)==0xdac10000U){bool zero=(word>>13)&1;if(!zero || ((word>>5)&31)==31)return nop;}
    if((word&0xfffffbe0U)==0xdac143e0U)return nop;
    switch(word){
    case 0xd503211fU:case 0xd503215fU:case 0xd503219fU:case 0xd50321dfU:case 0xd503231fU:case 0xd503235fU:
    case 0xd503239fU:case 0xd50323dfU:case 0xd503233fU:case 0xd503237fU:case 0xd50323bfU:case 0xd50323ffU:case 0xd50320ffU:return nop;
    }
    if(word==0xd65f0bffU || word==0xd65f0fffU)return 0xd65f03c0U;
    if((word&0xffdff800U)==0xd71f0800U || (word&0xffdff81fU)==0xd61f081fU){auto n=(word>>5)&31;if(n!=31)return ((word&(1U<<21))?0xd63f0000U:0xd61f0000U)|(n<<5);}
    if((word&0xff200400U)==0xf8200400U){
        auto target=word&31,base=(word>>5)&31,writeback=(word>>11)&1;
        std::int64_t immediate=(((word>>22)&1)<<9)|((word>>12)&0x1ff);if(immediate&0x200)immediate-=0x400;
        auto offset=immediate*8;
        if(!writeback){
            if(offset>=0 && offset<=32760)return 0xf9400000U|(std::uint32_t(offset/8)<<10)|(base<<5)|target;
            if(offset>=-256 && offset<=255)return 0xf8400000U|((std::uint32_t(offset)&0x1ff)<<12)|(base<<5)|target;
        }else if(offset>=-256 && offset<=255 && base!=target)return 0xf8400c00U|((std::uint32_t(offset)&0x1ff)<<12)|(base<<5)|target;
    }
    return word;
}
inline std::uint64_t rotate(std::uint64_t x,int n){return (x<<n)|(x>>(64-n));}
inline std::uint64_t pacga(std::uint64_t left,std::uint64_t right){
    // Preserve the reviewed Dynarmic CPU's per-system keyed MAC and key domain.
    constexpr std::uint64_t k0=0x6d616372756e2d70ULL,k1=0x616367612d6b6579ULL;
    auto a=0x736f6d6570736575ULL^k0,b=0x646f72616e646f6dULL^k1,c=0x6c7967656e657261ULL^k0,d=0x7465646279746573ULL^k1;
    auto round=[&]{a+=b;b=rotate(b,13);b^=a;a=rotate(a,32);c+=d;d=rotate(d,16);d^=c;a+=d;d=rotate(d,21);d^=a;c+=b;b=rotate(b,17);b^=c;c=rotate(c,32);};
    for(auto value:{left,right,std::uint64_t(16)<<56}){d^=value;round();round();a^=value;}
    c^=0xff;round();round();round();round();return (a^b^c^d)&0xffffffff00000000ULL;
}
}
