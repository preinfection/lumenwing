#pragma once
#include <atomic>
#include <chrono>
#include <cstdint>
#include <stdexcept>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
namespace macrun::shared {
class GuestClock {
    const std::uint64_t* page{};
    static constexpr std::uint64_t magic=0x4d52444247434c31ULL;
    static std::uint64_t host_now() {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    std::uint64_t load(unsigned i) const {return __atomic_load_n(page+i,__ATOMIC_ACQUIRE);}
public:
    ~GuestClock(){if(page)munmap(const_cast<std::uint64_t*>(page),4096);}
    void attach(int fd) {
        if(page)throw std::invalid_argument("Debugger clock already attached");
        struct stat info{};const int seals=fcntl(fd,F_GET_SEALS);
        if(fstat(fd,&info) || info.st_size!=4096 || seals<0 || (seals&(F_SEAL_GROW|F_SEAL_SHRINK))!=(F_SEAL_GROW|F_SEAL_SHRINK))throw std::invalid_argument("Debugger clock must have a sealed size");
        auto view=mmap(nullptr,4096,PROT_READ,MAP_SHARED,fd,0);
        if(view==MAP_FAILED)throw std::runtime_error("Debugger clock mmap failed");
        page=static_cast<const std::uint64_t*>(view);
        if(load(0)!=magic){munmap(view,4096);page=nullptr;throw std::invalid_argument("Invalid debugger clock ABI");}
    }
    std::uint64_t now() const {
        if(!page)return host_now();
        for(unsigned attempt=0;attempt<100000;++attempt){
            const auto seq=load(1);if(seq&1)continue;
            const auto paused=load(2),total=load(3),at=load(4);
            const auto value=(paused?at:host_now())-total;
            if(seq==load(1))return value;
        }
        throw std::runtime_error("Debugger clock writer stalled");
    }
    bool paused() const {return page && load(2)!=0;}
};
}
