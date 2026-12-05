#pragma once
// A file can be truncated after validation. Protect only the one actual atomic
// access from its synchronous SIGBUS. No VM result is invented or retried.
#include <atomic>
#include <csignal>
#include <csetjmp>
#include <cstdint>
#include <mutex>
#include <stdexcept>

namespace macrun::shared::file_atomic {
struct Scope {sigjmp_buf jump;std::uintptr_t begin{},end{};};
static_assert(std::atomic<Scope*>::is_always_lock_free);
inline thread_local std::atomic<Scope*> current_scope{nullptr};
inline std::mutex owner_mutex;
inline unsigned owners=0;
inline struct sigaction previous{};
inline void bus_handler(int number,siginfo_t* information,void* context) {
    auto* scope=current_scope.load(std::memory_order_acquire);
    const auto address=reinterpret_cast<std::uintptr_t>(information->si_addr);
    if(scope && information->si_code>0 && scope->begin<=address && address<scope->end)
        siglongjmp(scope->jump,1);
    // Outside the narrowly protected access, preserve the previous disposition.
    if(previous.sa_handler==SIG_IGN)return;
    if(previous.sa_handler==SIG_DFL){
        sigaction(number,&previous,nullptr);
        raise(number);return;
    }
    if(previous.sa_flags&SA_SIGINFO)previous.sa_sigaction(number,information,context);
    else previous.sa_handler(number);
}
struct Owner {
    Owner(){
        std::lock_guard lock(owner_mutex);
        if(!owners){
            struct sigaction action{};action.sa_sigaction=bus_handler;
            sigemptyset(&action.sa_mask);action.sa_flags=SA_SIGINFO;
            if(sigaction(SIGBUS,&action,&previous))throw std::runtime_error("Cannot establish shared-file atomic fault boundary");
        }
        ++owners;
    }
    ~Owner(){std::lock_guard lock(owner_mutex);if(!--owners)sigaction(SIGBUS,&previous,nullptr);}
    Owner(const Owner&)=delete;
};
template<class T> bool compare_exchange(T* pointer,T value,T expected,bool& exchanged) {
    // All objects crossed by siglongjmp here are trivially destructible. The
    // mutex and runtime ownership remain in the ordinary caller's frame.
    Scope scope;scope.begin=reinterpret_cast<std::uintptr_t>(pointer);scope.end=scope.begin+sizeof(T);
    auto* const outer=current_scope.load(std::memory_order_relaxed);
    if(sigsetjmp(scope.jump,1)){current_scope.store(outer,std::memory_order_release);return false;}
    current_scope.store(&scope,std::memory_order_release);
    exchanged=__atomic_compare_exchange(pointer,&expected,&value,false,__ATOMIC_SEQ_CST,__ATOMIC_SEQ_CST);
    current_scope.store(outer,std::memory_order_release);return true;
}
} // namespace macrun::shared::file_atomic
