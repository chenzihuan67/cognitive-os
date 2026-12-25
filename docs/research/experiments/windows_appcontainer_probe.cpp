// Native synthetic AppContainer qualification only; not a production launcher.
// Source/API comparison: Microsoft SandboxSecurityTools LaunchAppContainer,
// commit 8102bfc8dc3e244ec08e8204bd7d989e26a016e4 (MIT).
// No registry edits, network capability, inherited environment/handles or
// pre-existing profile. Only generated runner scratch paths are ACL-modified.
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <userenv.h>
#include <sddl.h>
#include <aclapi.h>
#include <objbase.h>
#include <filesystem>
#include <iostream>
#include <string>
#include <vector>
#include <stdexcept>

#pragma comment(lib,"userenv.lib")
#pragma comment(lib,"advapi32.lib")
#pragma comment(lib,"ws2_32.lib")
#pragma comment(lib,"ole32.lib")

struct Handle {
    HANDLE h=nullptr;
    explicit Handle(HANDLE value=nullptr):h(value){}
    ~Handle(){reset();}
    Handle(const Handle&)=delete;
    Handle& operator=(const Handle&)=delete;
    void reset(){if(h && h!=INVALID_HANDLE_VALUE) CloseHandle(h); h=nullptr;}
    bool good() const {return h && h!=INVALID_HANDLE_VALUE;}
};
struct Socket {
    SOCKET s=INVALID_SOCKET;
    explicit Socket(SOCKET value=INVALID_SOCKET):s(value){}
    ~Socket(){if(s!=INVALID_SOCKET) closesocket(s);}
    Socket(const Socket&)=delete;
    Socket& operator=(const Socket&)=delete;
};
struct Error { const char* stage; unsigned long code; };
void check(bool ok,const char* stage,unsigned long error=0) {
    if(!ok) throw Error{stage,error?error:GetLastError()};
}
std::wstring sid_string(PSID sid) {
    LPWSTR value=nullptr;
    check(ConvertSidToStringSidW(sid,&value)!=FALSE,"sid_string");
    std::wstring result(value); LocalFree(value); return result;
}
std::vector<BYTE> token_info(HANDLE token,TOKEN_INFORMATION_CLASS which) {
    DWORD length=0;
    GetTokenInformation(token,which,nullptr,0,&length);
    check(length>0 && length<=65536,"token_size");
    std::vector<BYTE> buffer(length);
    check(GetTokenInformation(token,which,buffer.data(),length,&length)!=FALSE,"token_information");
    return buffer;
}
std::wstring current_user() {
    HANDLE token=nullptr;
    check(OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token)!=FALSE,"parent_token");
    Handle owned(token);
    auto info=token_info(token,TokenUser);
    return sid_string(reinterpret_cast<TOKEN_USER*>(info.data())->User.Sid);
}

void acl(const std::wstring& path,const std::wstring& user,const std::wstring& app,
         bool directory,bool allowed) {
    const std::wstring flags=directory?L"OICI":L"";
    std::wstring sddl=L"D:P(A;"+flags+L";FA;;;SY)(A;"+flags+L";FA;;;BA)(A;"+flags+L";FA;;;"+user+L")";
    if(allowed) sddl+=L"(A;"+flags+L";GRGX;;;"+app+L")";
    PSECURITY_DESCRIPTOR sd=nullptr;
    check(ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.c_str(),SDDL_REVISION_1,&sd,nullptr)!=FALSE,
          "synthetic_acl_sddl");
    BOOL present=FALSE,defaulted=FALSE; PACL dacl=nullptr;
    if(!GetSecurityDescriptorDacl(sd,&present,&dacl,&defaulted) || !present || !dacl){
        LocalFree(sd); throw Error{"synthetic_acl_dacl",GetLastError()};
    }
    std::wstring mutable_path=path;
    DWORD result=SetNamedSecurityInfoW(mutable_path.data(),SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION|PROTECTED_DACL_SECURITY_INFORMATION,nullptr,nullptr,dacl,nullptr);
    LocalFree(sd);
    check(result==ERROR_SUCCESS,"synthetic_acl_apply",result);
}

constexpr char CANARY[]="public synthetic probe";
void create_canary(const std::wstring& path) {
    Handle file(CreateFileW(path.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr));
    check(file.good(),"create_canary");
    DWORD wrote=0;
    check(WriteFile(file.h,CANARY,sizeof(CANARY)-1,&wrote,nullptr) && wrote==sizeof(CANARY)-1,"write_canary");
}
bool readable(const std::wstring& path) {
    Handle file(CreateFileW(path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr));
    if(!file.good()) return false;
    char bytes[sizeof(CANARY)]={}; DWORD read=0;
    return ReadFile(file.h,bytes,sizeof(bytes),&read,nullptr) && read==sizeof(CANARY)-1 &&
        std::string(bytes,read)==CANARY;
}
bool access_denied(const std::wstring& path,DWORD access) {
    Handle file(CreateFileW(path.c_str(),access,FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr));
    return !file.good() && GetLastError()==ERROR_ACCESS_DENIED;
}
sockaddr_in loopback(unsigned short port) {
    sockaddr_in address{}; address.sin_family=AF_INET;
    address.sin_port=htons(port); address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    return address;
}
int loopback_connect(unsigned short port) {
    Socket sock(socket(AF_INET,SOCK_STREAM,IPPROTO_TCP));
    if(sock.s==INVALID_SOCKET) return WSAGetLastError();
    u_long nonblocking=1;
    if(ioctlsocket(sock.s,FIONBIO,&nonblocking)==SOCKET_ERROR) return WSAGetLastError();
    auto address=loopback(port);
    if(connect(sock.s,reinterpret_cast<sockaddr*>(&address),sizeof(address))==0) return 0;
    int error=WSAGetLastError();
    if(error!=WSAEWOULDBLOCK) return error;
    fd_set write_set,fail_set; FD_ZERO(&write_set);FD_ZERO(&fail_set);
    FD_SET(sock.s,&write_set);FD_SET(sock.s,&fail_set);
    timeval timeout{5,0};
    int selected=select(0,nullptr,&write_set,&fail_set,&timeout);
    if(selected==0) return WSAETIMEDOUT;
    if(selected==SOCKET_ERROR) return WSAGetLastError();
    int size=sizeof(error);
    if(getsockopt(sock.s,SOL_SOCKET,SO_ERROR,reinterpret_cast<char*>(&error),&size)==SOCKET_ERROR)
        return WSAGetLastError();
    return error;
}

std::wstring quote(const std::wstring& text) {
    // All inputs are generated local paths, numeric port or SID, no arbitrary commands.
    check(text.find(L'\"')==std::wstring::npos,"invalid_argument");
    return L"\""+text+L"\"";
}

int child(int argc,wchar_t** argv) {
    if(argc!=7) return 201;
    DWORD failed=0;
    int network_error=0; bool started_winsock=false;
    try {
        HANDLE raw=nullptr;
        check(OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&raw)!=FALSE,"child_token");
        Handle token(raw);
        auto flag=token_info(token.h,TokenIsAppContainer);
        if(*reinterpret_cast<DWORD*>(flag.data())!=1) failed|=1;
        auto capabilities=token_info(token.h,TokenCapabilities);
        if(reinterpret_cast<TOKEN_GROUPS*>(capabilities.data())->GroupCount!=0) failed|=2;
        auto sid=token_info(token.h,TokenAppContainerSid);
        if(sid_string(reinterpret_cast<TOKEN_APPCONTAINER_INFORMATION*>(sid.data())->TokenAppContainer)!=argv[5])
            failed|=4;
        if(!readable(argv[2])) failed|=8;
        if(!access_denied(argv[3],GENERIC_READ)) failed|=16;
        if(!access_denied(argv[2],GENERIC_WRITE)) failed|=32;
        WSADATA ws{};
        network_error=WSAStartup(MAKEWORD(2,2),&ws);
        if(network_error!=0) failed|=64;
        else {
            started_winsock=true;
            network_error=loopback_connect(static_cast<unsigned short>(std::stoul(argv[4])));
            if(network_error!=WSAEACCES && network_error!=WSAETIMEDOUT) failed|=64;
            WSACleanup();
        }
        BOOL in_job=FALSE;
        if(!IsProcessInJob(GetCurrentProcess(),nullptr,&in_job)||!in_job) failed|=128;
        // A harmless extra process must not launch inside active-process=1 job.
        STARTUPINFOW si{}; si.cb=sizeof(si);
        PROCESS_INFORMATION pi{};
        std::wstring cmd=quote(argv[6])+L" --marker";
        if(CreateProcessW(argv[6],cmd.data(),nullptr,nullptr,FALSE,CREATE_NO_WINDOW,
                          nullptr,nullptr,&si,&pi)){
            TerminateProcess(pi.hProcess,1);WaitForSingleObject(pi.hProcess,2000);
            CloseHandle(pi.hThread);CloseHandle(pi.hProcess);
            failed|=256;
        } else if(GetLastError()!=ERROR_ACCESS_DENIED && GetLastError()!=ERROR_NOT_ENOUGH_QUOTA) {
            failed|=512;
        }
    } catch(...) {return 202;}
    return static_cast<int>(failed | (started_winsock?1024u:0u) | (static_cast<DWORD>(network_error)<<11));
}

int wmain(int argc,wchar_t** argv) {
    if(argc>=2 && std::wstring(argv[1])==L"--child") return child(argc,argv);
    if(argc==2 && std::wstring(argv[1])==L"--marker") return 203;
    if(argc!=1) return 204;
    std::wstring moniker,root;
    PSID app_sid=nullptr; bool created_profile=false,created_root=false,wsa=false;
    DWORD exit_code=9999,checks_mask=9999,network_error=9999;
    bool winsock_started=false,unexpected_connection=false;
    bool qualified=false;
    try {
        GUID guid{};
        check(SUCCEEDED(CoCreateGuid(&guid)),"unique_probe_identifier");
        wchar_t guid_text[40]={};
        check(StringFromGUID2(guid,guid_text,40)>0,"format_probe_identifier");
        moniker=L"CognitiveOS.Probe.";
        for(wchar_t c:std::wstring(guid_text)) if(c!=L'{' && c!=L'}') moniker+=c;
        HRESULT hr=CreateAppContainerProfile(moniker.c_str(),L"Cognitive OS synthetic probe",
            L"Disposable runner capability test",nullptr,0,&app_sid);
        check(SUCCEEDED(hr) && app_sid,"create_appcontainer_profile",static_cast<unsigned long>(hr));
        created_profile=true;
        const auto app=sid_string(app_sid),user=current_user();
        wchar_t temp[MAX_PATH+1]={},module[MAX_PATH+1]={},windows[MAX_PATH+1]={},local[MAX_PATH+1]={};
        DWORD n=GetTempPathW(MAX_PATH,temp);
        check(n>0 && n<MAX_PATH,"temp_path");
        n=GetModuleFileNameW(nullptr,module,MAX_PATH);
        check(n>0 && n<MAX_PATH,"module_path");
        n=GetWindowsDirectoryW(windows,MAX_PATH);
        check(n>0 && n<MAX_PATH,"windows_path");
        n=GetEnvironmentVariableW(L"LOCALAPPDATA",local,MAX_PATH);
        check(n>0 && n<MAX_PATH,"required_localappdata");
        root=std::wstring(temp)+moniker;
        check(CreateDirectoryW(root.c_str(),nullptr)!=FALSE,"create_scratch");
        created_root=true;
        acl(root,user,app,true,true);
        auto allow=root+L"\\allowed",deny=root+L"\\denied";
        check(CreateDirectoryW(allow.c_str(),nullptr)!=FALSE,"create_allow");
        acl(allow,user,app,true,true);
        check(CreateDirectoryW(deny.c_str(),nullptr)!=FALSE,"create_deny");
        acl(deny,user,app,true,false);
        auto permitted=allow+L"\\public.txt",forbidden=deny+L"\\canary.txt",exe=allow+L"\\probe.exe";
        create_canary(permitted);create_canary(forbidden);
        acl(permitted,user,app,false,true);acl(forbidden,user,app,false,false);
        check(CopyFileW(module,exe.c_str(),TRUE)!=FALSE,"copy_synthetic_exe");
        acl(exe,user,app,false,true);
        check(readable(permitted)&&readable(forbidden),"parent_positive_file_control");
        WSADATA ws{}; int socket_error=WSAStartup(MAKEWORD(2,2),&ws);
        check(socket_error==0,"parent_wsa_start",static_cast<unsigned long>(socket_error)); wsa=true;
        Socket listener(socket(AF_INET,SOCK_STREAM,IPPROTO_TCP));
        check(listener.s!=INVALID_SOCKET,"parent_socket",WSAGetLastError());
        auto address=loopback(0);int length=sizeof(address);
        check(bind(listener.s,reinterpret_cast<sockaddr*>(&address),sizeof(address))==0 &&
              listen(listener.s,4)==0 &&
              getsockname(listener.s,reinterpret_cast<sockaddr*>(&address),&length)==0,
              "parent_loopback_listen",WSAGetLastError());
        auto port=ntohs(address.sin_port);
        check(loopback_connect(port)==0,"parent_positive_loopback_control");
        { Socket control(accept(listener.s,nullptr,nullptr));
          check(control.s!=INVALID_SOCKET,"parent_positive_accept",WSAGetLastError()); }

        // Standard native AppContainer startup attribute. No capabilities.
        SECURITY_CAPABILITIES capabilities{}; capabilities.AppContainerSid=app_sid;
        SIZE_T bytes=0;InitializeProcThreadAttributeList(nullptr,1,0,&bytes);
        check(bytes>0 && bytes<65536,"attribute_list_size");
        std::vector<BYTE> storage(bytes);
        auto attributes=reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.data());
        check(InitializeProcThreadAttributeList(attributes,1,0,&bytes)!=FALSE,"initialize_attributes");
        struct AttrCleanup { LPPROC_THREAD_ATTRIBUTE_LIST p; ~AttrCleanup(){DeleteProcThreadAttributeList(p);} } cleanup{attributes};
        check(UpdateProcThreadAttribute(attributes,0,PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
              &capabilities,sizeof(capabilities),nullptr,nullptr)!=FALSE,"security_capabilities");

        Handle job(CreateJobObjectW(nullptr,nullptr));
        check(job.good(),"create_job");
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit{};
        limit.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_ACTIVE_PROCESS|
            JOB_OBJECT_LIMIT_PROCESS_MEMORY|JOB_OBJECT_LIMIT_JOB_MEMORY|
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_PROCESS_TIME;
        limit.BasicLimitInformation.ActiveProcessLimit=1;
        limit.BasicLimitInformation.PerProcessUserTimeLimit.QuadPart=5*10000000LL;
        limit.ProcessMemoryLimit=128*1024*1024;limit.JobMemoryLimit=128*1024*1024;
        check(SetInformationJobObject(job.h,JobObjectExtendedLimitInformation,&limit,sizeof(limit))!=FALSE,"job_limits");
        STARTUPINFOEXW startup{};startup.StartupInfo.cb=sizeof(startup);startup.lpAttributeList=attributes;
        PROCESS_INFORMATION pi{};
        std::wstring cmd=quote(exe)+L" --child "+quote(permitted)+L" "+quote(forbidden)+L" "+
            std::to_wstring(port)+L" "+quote(app)+L" "+quote(exe);
        // Explicit minimum environment; LOCALAPPDATA is required for native
        // profile resolution (203 otherwise). Never log its value.
        std::wstring env;
        for(const auto& entry:{std::wstring(L"LOCALAPPDATA=")+local,std::wstring(L"SystemRoot=")+windows,std::wstring(L"TEMP=")+allow,
                              std::wstring(L"TMP=")+allow,std::wstring(L"WINDIR=")+windows}){
            env+=entry;env.push_back(L'\0');
        }
        env.push_back(L'\0');
        check(CreateProcessW(exe.c_str(),cmd.data(),nullptr,nullptr,FALSE,
            EXTENDED_STARTUPINFO_PRESENT|CREATE_SUSPENDED|CREATE_NO_WINDOW|CREATE_UNICODE_ENVIRONMENT,
            env.data(),allow.c_str(),&startup.StartupInfo,&pi)!=FALSE,"create_appcontainer_process");
        Handle process(pi.hProcess),thread(pi.hThread);
        if(!AssignProcessToJobObject(job.h,process.h)){
            DWORD error=GetLastError();TerminateProcess(process.h,1);WaitForSingleObject(process.h,2000);
            throw Error{"assign_job",error};
        }
        BOOL assigned=FALSE;
        check(IsProcessInJob(process.h,job.h,&assigned) && assigned,"verify_job_membership");
        check(ResumeThread(thread.h)!=DWORD(-1),"resume_appcontainer");
        DWORD waited=WaitForSingleObject(process.h,15000);
        if(waited!=WAIT_OBJECT_0){
            TerminateJobObject(job.h,1);WaitForSingleObject(process.h,2000);
            throw Error{"appcontainer_timeout",waited};
        }
        check(GetExitCodeProcess(process.h,&exit_code)!=FALSE,"child_exit_code");
        checks_mask=exit_code&1023u; winsock_started=(exit_code&1024u)!=0; network_error=exit_code>>11;
        fd_set incoming;FD_ZERO(&incoming);FD_SET(listener.s,&incoming);timeval immediate{0,0};
        int ready=select(0,&incoming,nullptr,nullptr,&immediate);
        check(ready>=0,"parent_loopback_result",WSAGetLastError());
        unexpected_connection=ready>0;
        check(checks_mask==0 && winsock_started && (network_error==WSAEACCES || network_error==WSAETIMEDOUT) && !unexpected_connection,
              "native_child_checks",exit_code);
        check(readable(permitted)&&readable(forbidden),"canaries_unchanged");
        qualified=true;
    } catch(const Error& e) {
        // Fixed stage and numeric OS status, no paths, security identifiers or inputs.
        std::cerr<<"probe failed stage="<<e.stage<<" code="<<e.code<<"\n";
    } catch(...) {std::cerr<<"probe failed unexpected error\n";}
    if(wsa) WSACleanup();
    if(app_sid) FreeSid(app_sid);
    bool profile_clean=!created_profile||SUCCEEDED(DeleteAppContainerProfile(moniker.c_str()));
    bool scratch_clean=!created_root;
    if(created_root){
        std::error_code ec;std::filesystem::remove_all(root,ec);
        scratch_clean=!ec && !std::filesystem::exists(root,ec);
    }
    std::cout<<"{\"synthetic\":true,\"appcontainer_differential_qualified\":"<<(qualified?"true":"false")
             <<",\"child_exit_code\":"<<exit_code<<",\"checks_mask\":"<<checks_mask
             <<",\"network_error\":"<<network_error<<",\"winsock_started\":"<<(winsock_started?"true":"false")
             <<",\"network_outcome\":\""<<(network_error==WSAEACCES?"access_denied":network_error==WSAETIMEDOUT?"bounded_timeout":"other")<<"\""
             <<",\"unexpected_loopback_connection\":"<<(unexpected_connection?"true":"false")
             <<",\"profile_cleaned\":"<<(profile_clean?"true":"false")
             <<",\"scratch_cleaned\":"<<(scratch_clean?"true":"false")
             <<",\"production_parser_integrated\":false}\n";
    return qualified&&profile_clean&&scratch_clean?0:1;
}
