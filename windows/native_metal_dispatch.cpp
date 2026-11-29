// Fixed ABI dispatcher for owned Metal handles; executes the real Rust bridge.
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <new>
using U=uint64_t;
using P=void*;
struct Command { U op,a[9]; };
static_assert(sizeof(Command)==80,"Native drawing command ABI changed");
struct Resource { P pointer;uint32_t kind; };
struct Dispatcher {
    P fn[18]{};
    std::unordered_map<U,Resource> resources;
    U calls=0,uploads=0,failed_index=0,failed_op=0;
};
enum { Encoder=1,Buffer=2,Pipeline=3,Texture=4,Sampler=5,Depth=6 };
static P resource(Dispatcher*d,U id,uint32_t kind,bool nullable=false){
    if(!id&&nullable)return nullptr;
    auto i=d->resources.find(id);
    return i!=d->resources.end()&&i->second.kind==kind?i->second.pointer:nullptr;
}
template<class T> static T scalar(U bits){T value;std::memcpy(&value,&bits,sizeof(value));return value;}
extern "C" {
__declspec(dllexport) uint32_t macrun_dispatch_abi(){return 1;}
__declspec(dllexport) P macrun_dispatch_new(P const*functions){
    if(!functions)return nullptr;
    for(unsigned i=0;i<18;i++)if(!functions[i])return nullptr;
    auto*d=new(std::nothrow)Dispatcher;
    if(d)std::memcpy(d->fn,functions,sizeof(d->fn));
    return d;
}
__declspec(dllexport) void macrun_dispatch_free(Dispatcher*d){delete d;}
__declspec(dllexport) int macrun_dispatch_resource(Dispatcher*d,U id,P pointer,uint32_t kind){
    if(!d||!id||!pointer||kind<1||kind>6||d->resources.size()>=65536||d->resources.count(id))return 0;
    d->resources.emplace(id,Resource{pointer,kind});return 1;
}
__declspec(dllexport) int macrun_dispatch_forget(Dispatcher*d,U id){return d&&d->resources.erase(id)==1;}
__declspec(dllexport) int macrun_dispatch_run(Dispatcher*d,const Command*commands,U count,const unsigned char*payload,U bytes){
    if(!d||!commands||count>8192||!count||bytes>16*1024*1024||(!payload&&bytes))return 0;
    // Validate the entire batch before its first GPU state change or upload.
    for(U i=0;i<count;i++){
        const auto&c=commands[i];auto a=c.a;bool valid=c.op>=1&&c.op<=17;
        if(valid&&c.op!=17)valid=resource(d,a[0],Encoder)!=nullptr;
        uint32_t kind=0;unsigned index=1;bool nullable=false;
        switch(c.op){
        case 7:kind=Depth;nullable=true;break;
        case 8:case 9:kind=Sampler;nullable=true;break;
        case 10:case 11:kind=Buffer;nullable=true;break;
        case 13:kind=Buffer;index=4;break;
        case 14:kind=Pipeline;break;
        case 15:case 16:kind=Texture;nullable=true;break;
        case 17:{
            P b=resource(d,a[0],Buffer);
            valid=b&&a[3]<=bytes&&a[2]<=bytes-a[3]&&a[1]<=a[4]&&a[2]<=a[4]-a[1];
            if(valid)valid=reinterpret_cast<U(*)(P)>(d->fn[16])(b)==a[4]&&reinterpret_cast<P(*)(P)>(d->fn[17])(b);
            break;
        }
        default:break;
        }
        if(kind)valid=valid&&((nullable&&!a[index])||resource(d,a[index],kind));
        if(!valid){d->failed_index=i;d->failed_op=c.op;return 0;}
    }
    for(U i=0;i<count;i++){
        const auto&c=commands[i];auto a=c.a;P e=resource(d,a[0],Encoder);bool ok=false;
        P f=c.op<=16?d->fn[c.op-1]:nullptr;
        switch(c.op){
        case 1:ok=reinterpret_cast<bool(*)(P,U,U,U,U)>(f)(e,a[1],a[2],a[3],a[4]);break;
        case 2:ok=reinterpret_cast<bool(*)(P,double,double,double,double,double,double)>(f)(e,scalar<double>(a[1]),scalar<double>(a[2]),scalar<double>(a[3]),scalar<double>(a[4]),scalar<double>(a[5]),scalar<double>(a[6]));break;
        case 3:ok=reinterpret_cast<bool(*)(P,uint32_t,uint32_t)>(f)(e,uint32_t(a[1]),uint32_t(a[2]));break;
        case 4:ok=reinterpret_cast<bool(*)(P,float,float,float,float)>(f)(e,scalar<float>(a[1]),scalar<float>(a[2]),scalar<float>(a[3]),scalar<float>(a[4]));break;
        case 5:case 6:ok=reinterpret_cast<bool(*)(P,U)>(f)(e,a[1]);break;
        case 7:ok=reinterpret_cast<bool(*)(P,P)>(f)(e,resource(d,a[1],Depth,true));break;
        case 8:case 9:ok=reinterpret_cast<bool(*)(P,P,uint32_t)>(f)(e,resource(d,a[1],Sampler,true),uint32_t(a[2]));break;
        case 10:case 11:ok=reinterpret_cast<bool(*)(P,P,U,uint32_t)>(f)(e,resource(d,a[1],Buffer,true),a[2],uint32_t(a[3]));break;
        case 12:ok=reinterpret_cast<bool(*)(P,U,U,U,U,U)>(f)(e,a[1],a[2],a[3],a[4],a[5]);break;
        case 13:ok=reinterpret_cast<bool(*)(P,U,U,U,P,U,U,int64_t,U)>(f)(e,a[1],a[2],a[3],resource(d,a[4],Buffer),a[5],a[6],scalar<int64_t>(a[7]),a[8]);break;
        case 14:ok=reinterpret_cast<bool(*)(P,P)>(f)(e,resource(d,a[1],Pipeline));break;
        case 15:case 16:ok=reinterpret_cast<bool(*)(P,P,uint32_t)>(f)(e,resource(d,a[1],Texture,true),uint32_t(a[2]));break;
        case 17:{P b=resource(d,a[0],Buffer);auto*destination=static_cast<unsigned char*>(reinterpret_cast<P(*)(P)>(d->fn[17])(b));std::memcpy(destination+a[1],payload+a[3],a[2]);d->uploads+=a[2];ok=true;break;}
        }
        if(!ok){d->failed_index=i;d->failed_op=c.op;return 0;}
        if(c.op!=17)++d->calls;
    }
    return 1;
}
__declspec(dllexport) void macrun_dispatch_counts(Dispatcher*d,U*out){if(d&&out){out[0]=d->calls;out[1]=d->uploads;out[2]=d->failed_index;out[3]=d->failed_op;}}
}
