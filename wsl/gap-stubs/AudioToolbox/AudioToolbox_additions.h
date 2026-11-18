#ifndef AUDIOTOOLBOX_ADDITIONS_H
#define AUDIOTOOLBOX_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * CoreAudio & AudioToolbox Fundamental ABI Types & FourCC Constants
 * ============================================================================ */

typedef int32_t OSStatus;
typedef uint32_t OSType;
typedef uint32_t UInt32;
typedef int32_t SInt32;
typedef int64_t SInt64;
typedef double Float64;
typedef float Float32;
typedef uint8_t Boolean;

typedef uint32_t SystemSoundID;
typedef uint32_t AudioFormatPropertyID;
typedef uint32_t AudioFilePropertyID;
typedef uint32_t ExtAudioFilePropertyID;
typedef uint32_t AudioServicesPropertyID;
typedef uint32_t AudioUnitPropertyID;
typedef uint32_t AudioUnitScope;
typedef uint32_t AudioUnitElement;
typedef uint32_t AudioUnitParameterID;
typedef float AudioUnitParameterValue;
typedef uint32_t AudioUnitRenderActionFlags;

enum {
    noErr                                       = 0,
    kAudio_ParamError                           = -50,
    kAudio_UnimplementedError                   = -4,
    kAudio_FileNotFoundError                    = -43,
    kAudio_MemFullError                         = -108,

    kAudioUnitErr_InvalidProperty               = -10879,
    kAudioUnitErr_InvalidParameter              = -10878,
    kAudioUnitErr_InvalidElement                = -10877,
    kAudioUnitErr_NoConnection                  = -10876,
    kAudioUnitErr_FailedInitialization          = -10875,
    kAudioUnitErr_TooManyFramesToProcess        = -10874,
    kAudioUnitErr_InvalidFile                   = -10871,
    kAudioUnitErr_FormatNotSupported            = -10868,
    kAudioUnitErr_Uninitialized                 = -10867,
    kAudioUnitErr_InvalidScope                  = -10866,
    kAudioUnitErr_PropertyNotWritable           = -10865,
    kAudioComponentErr_InstanceInvalidated      = -66749,

    kAudioFileUnsupportedFileTypeError          = 0x7479703F, /* 'typ?' */
    kAudioFileUnsupportedDataFormatError        = 0x666D743F, /* 'fmt?' */
    kAudioFileInvalidFileError                  = 0x6474613F, /* 'dta?' */
    kAudioFileEndOfFileError                    = -39,
    kAudioFilePositionError                     = -40,
    kAudioFileNotOpenError                      = -38,

    kAudioServicesNoError                       = 0,
    kAudioServicesUnsupportedPropertyError      = 0x7074793F, /* 'pty?' */
    kAudioServicesBadPropertySizeError          = 0x2173697A, /* '!siz' */
    kAudioServicesSystemSoundUnspecifiedError   = -1500
};

/* Format IDs & Flags */
enum {
    kAudioFormatLinearPCM               = 0x6C70636DU, /* 'lpcm' */
    kAudioFormatMPEG4AAC                = 0x61616320U, /* 'aac ' */
    kAudioFormatMPEGLayer3              = 0x2E6D7033U, /* '.mp3' */
    kAudioFormatAppleLossless           = 0x616C6163U, /* 'alac' */
    kAudioFormatFLAC                    = 0x666C6163U, /* 'flac' */
    kAudioFormatULaw                    = 0x756C6177U, /* 'ulaw' */

    kAudioFormatFlagIsFloat             = (1U << 0),
    kAudioFormatFlagIsBigEndian         = (1U << 1),
    kAudioFormatFlagIsSignedInteger     = (1U << 2),
    kAudioFormatFlagIsPacked            = (1U << 3),
    kAudioFormatFlagIsNonInterleaved    = (1U << 5)
};

/* Component Types & Subtypes */
enum {
    kAudioUnitType_Output                   = 0x61756F75U, /* 'auou' */
    kAudioUnitType_FormatConverter          = 0x61756663U, /* 'aufc' */
    kAudioUnitType_Effect                   = 0x61756678U, /* 'aufx' */
    kAudioUnitType_Mixer                    = 0x61756D78U, /* 'aumx' */
    kAudioUnitSubType_DefaultOutput         = 0x64656620U, /* 'def ' */
    kAudioUnitSubType_SystemOutput          = 0x73797320U, /* 'sys ' */
    kAudioUnitSubType_HALOutput             = 0x6168616CU, /* 'ahal' */
    kAudioUnitSubType_NewTimePitch          = 0x6E757470U, /* 'nutp' */
    kAudioUnitSubType_DynamicsProcessor     = 0x64636D70U, /* 'dcmp' */
    kAudioUnitSubType_MultiChannelMixer     = 0x6D636D78U, /* 'mcmx' */
    kAudioUnitManufacturer_Apple            = 0x6170706CU  /* 'appl' */
};

/* Scopes & Properties */
enum {
    kAudioUnitScope_Global                  = 0,
    kAudioUnitScope_Input                   = 1,
    kAudioUnitScope_Output                  = 2,

    kAudioUnitProperty_SampleRate           = 2,
    kAudioUnitProperty_StreamFormat         = 8,
    kAudioUnitProperty_MaximumFramesPerSlice = 14,
    kAudioUnitProperty_BypassEffect         = 21,
    kAudioUnitProperty_SetRenderCallback    = 23,
    kAudioUnitProperty_Latency              = 12,

    kAudioFormatProperty_FormatInfo         = 0x666D7469U, /* 'fmti' */
    kAudioFormatProperty_FormatName         = 0x666E616DU, /* 'fnam' */
    kAudioFormatProperty_ASBDFromESDS       = 0x65737364U, /* 'essd' */
    kAudioFormatProperty_AreChannelLayoutsEquivalent = 0x63686571U, /* 'cheq' */

    kAudioFilePropertyFileFormat            = 0x66666D74U, /* 'ffmt' */
    kAudioFilePropertyDataFormat            = 0x64666D74U, /* 'dfmt' */
    kAudioFilePropertyAudioDataByteCount    = 0x62636E74U, /* 'bcnt' */
    kAudioFilePropertyAudioDataPacketCount  = 0x70636E74U, /* 'pcnt' */
    kAudioFilePropertyMaximumPacketSize     = 0x70737A65U, /* 'psze' */
    kAudioFilePropertyDataOffset            = 0x646F6666U, /* 'doff' */
    kAudioFilePropertyEstimatedDuration     = 0x65647572U, /* 'edur' */

    kExtAudioFileProperty_FileDataFormat    = 0x66666D74U, /* 'ffmt' */
    kExtAudioFileProperty_ClientDataFormat  = 0x63666D74U, /* 'cfmt' */
    kExtAudioFileProperty_FileLengthFrames  = 0x2366726DU, /* '#frm' */
    kExtAudioFileProperty_AudioFile         = 0x6166696CU, /* 'afil' */

    kAudioServicesPropertyIsUISound                 = 0x69737569U, /* 'isui' */
    kAudioServicesPropertyCompletePlaybackIfAppDies = 0x69666469U, /* 'ifdi' */

    kSystemSoundID_UserPreferredAlert       = 0x00001000U,
    kSystemSoundID_FlashScreen              = 0x00000FFEU
};

typedef struct AudioStreamBasicDescription {
    Float64 mSampleRate;
    UInt32 mFormatID;
    UInt32 mFormatFlags;
    UInt32 mBytesPerPacket;
    UInt32 mFramesPerPacket;
    UInt32 mBytesPerFrame;
    UInt32 mChannelsPerFrame;
    UInt32 mBitsPerChannel;
    UInt32 mReserved;
} AudioStreamBasicDescription;

typedef struct AudioBuffer {
    UInt32 mNumberChannels;
    UInt32 mDataByteSize;
    void *mData;
} AudioBuffer;

typedef struct AudioBufferList {
    UInt32 mNumberBuffers;
    AudioBuffer mBuffers[1];
} AudioBufferList;

typedef struct AudioComponentDescription {
    OSType componentType;
    OSType componentSubType;
    OSType componentManufacturer;
    UInt32 componentFlags;
    UInt32 componentFlagsMask;
} AudioComponentDescription;

typedef struct AudioTimeStamp {
    Float64 mSampleTime;
    uint64_t mHostTime;
    Float64 mRateScalar;
    uint64_t mWordClockTime;
    uint32_t mSMPTETime[6];
    UInt32 mFlags;
    UInt32 mReserved;
} AudioTimeStamp;

typedef struct OpaqueAudioComponent *AudioComponent;
typedef struct OpaqueAudioComponentInstance *AudioComponentInstance;
typedef AudioComponentInstance AudioUnit;
typedef struct OpaqueAudioFileID *AudioFileID;
typedef struct OpaqueExtAudioFile *ExtAudioFileRef;
typedef struct ExtendedAudioBufferList ExtendedAudioBufferList;

/* Clang Void Block ABI for AudioServicesPlaySystemSoundWithCompletion */
typedef struct ATVoidBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    void (*invoke)(void *block_self);
    void *descriptor;
} ATVoidBlockLiteral;

typedef OSStatus (*AURenderCallback)(void *inRefCon,
                                     AudioUnitRenderActionFlags *ioActionFlags,
                                     const AudioTimeStamp *inTimeStamp,
                                     UInt32 inBusNumber,
                                     UInt32 inNumberFrames,
                                     AudioBufferList *ioData);

typedef struct AURenderCallbackStruct {
    AURenderCallback inputProc;
    void *inputProcRefCon;
} AURenderCallbackStruct;

typedef void (*AudioUnitPropertyListenerProc)(void *inRefCon,
                                              AudioUnit inUnit,
                                              AudioUnitPropertyID inID,
                                              AudioUnitScope inScope,
                                              AudioUnitElement inElement);

typedef OSStatus (*AudioFile_ReadProc)(void *inClientData,
                                       SInt64 inPosition,
                                       UInt32 requestCount,
                                       void *buffer,
                                       UInt32 *actualCount);
typedef SInt64 (*AudioFile_GetSizeProc)(void *inClientData);

/* ============================================================================
 * Diagnostic Call Logger
 * ============================================================================ */

void ATAdditionsSetLogStderr(bool enabled);
uint64_t ATAdditionsGetLoggedCallCount(void);
const char *ATAdditionsGetLastLoggedFunction(void);
void ATAdditionsLogCall(const char *func, const char *fmt, ...);

/* ============================================================================
 * 1. AudioServices (System Sound & Completion Block Engine)
 * ============================================================================ */

OSStatus AudioServicesCreateSystemSoundID(const char *inFileURL, SystemSoundID *outSystemSoundID);
OSStatus AudioServicesDisposeSystemSoundID(SystemSoundID inSystemSoundID);
void AudioServicesPlaySystemSound(SystemSoundID inSystemSoundID);
void AudioServicesPlayAlertSound(SystemSoundID inSystemSoundID);
void AudioServicesPlaySystemSoundWithCompletion(SystemSoundID inSystemSoundID, void *inCompletionBlock);
OSStatus AudioServicesStopSystemSound(SystemSoundID inSystemSoundID, Boolean inStopNow);
OSStatus AudioServicesGetPropertyInfo(AudioServicesPropertyID inPropertyID,
                                      UInt32 inSpecifierSize,
                                      const void *inSpecifier,
                                      UInt32 *outPropertyDataSize,
                                      Boolean *outWritable);
OSStatus AudioServicesGetProperty(AudioServicesPropertyID inPropertyID,
                                  UInt32 inSpecifierSize,
                                  const void *inSpecifier,
                                  UInt32 *ioPropertyDataSize,
                                  void *outPropertyData);
OSStatus AudioServicesSetProperty(AudioServicesPropertyID inPropertyID,
                                  UInt32 inSpecifierSize,
                                  const void *inSpecifier,
                                  UInt32 inPropertyDataSize,
                                  const void *inPropertyData);

/* ============================================================================
 * 2. AudioComponent & AudioUnit DSP Graph Engine
 * ============================================================================ */

AudioComponent AudioComponentFindNext(AudioComponent inComponent, const AudioComponentDescription *inDesc);
UInt32 AudioComponentCount(const AudioComponentDescription *inDesc);
OSStatus AudioComponentGetDescription(AudioComponent inComponent, AudioComponentDescription *outDesc);
OSStatus AudioComponentGetVersion(AudioComponent inComponent, UInt32 *outVersion);
OSStatus AudioComponentInstanceNew(AudioComponent inComponent, AudioComponentInstance *outInstance);
OSStatus AudioComponentInstanceDispose(AudioComponentInstance inInstance);

OSStatus AudioUnitInitialize(AudioUnit inUnit);
OSStatus AudioUnitUninitialize(AudioUnit inUnit);
OSStatus AudioUnitReset(AudioUnit inUnit, AudioUnitScope inScope, AudioUnitElement inElement);
OSStatus AudioUnitGetPropertyInfo(AudioUnit inUnit,
                                  AudioUnitPropertyID inID,
                                  AudioUnitScope inScope,
                                  AudioUnitElement inElement,
                                  UInt32 *outDataSize,
                                  Boolean *outWritable);
OSStatus AudioUnitGetProperty(AudioUnit inUnit,
                              AudioUnitPropertyID inID,
                              AudioUnitScope inScope,
                              AudioUnitElement inElement,
                              void *outData,
                              UInt32 *ioDataSize);
OSStatus AudioUnitSetProperty(AudioUnit inUnit,
                              AudioUnitPropertyID inID,
                              AudioUnitScope inScope,
                              AudioUnitElement inElement,
                              const void *inData,
                              UInt32 inDataSize);
OSStatus AudioUnitGetParameter(AudioUnit inUnit,
                               AudioUnitParameterID inID,
                               AudioUnitScope inScope,
                               AudioUnitElement inElement,
                               AudioUnitParameterValue *outValue);
OSStatus AudioUnitSetParameter(AudioUnit inUnit,
                               AudioUnitParameterID inID,
                               AudioUnitScope inScope,
                               AudioUnitElement inElement,
                               AudioUnitParameterValue inValue,
                               UInt32 inBufferOffsetInFrames);
OSStatus AudioUnitAddPropertyListener(AudioUnit inUnit,
                                      AudioUnitPropertyID inID,
                                      AudioUnitPropertyListenerProc inProc,
                                      void *inProcUserData);
OSStatus AudioUnitRemovePropertyListenerWithUserData(AudioUnit inUnit,
                                                     AudioUnitPropertyID inID,
                                                     AudioUnitPropertyListenerProc inProc,
                                                     void *inProcUserData);
OSStatus AudioUnitRender(AudioUnit inUnit,
                         AudioUnitRenderActionFlags *ioActionFlags,
                         const AudioTimeStamp *inTimeStamp,
                         UInt32 inOutputBusNumber,
                         UInt32 inNumberFrames,
                         AudioBufferList *ioData);

/* ============================================================================
 * 3. AudioFormat, AudioFile, ExtAudioFile & ExtendedAudioBufferList
 * ============================================================================ */

OSStatus AudioFormatGetPropertyInfo(AudioFormatPropertyID inPropertyID,
                                    UInt32 inSpecifierSize,
                                    const void *inSpecifier,
                                    UInt32 *outPropertyDataSize);
OSStatus AudioFormatGetProperty(AudioFormatPropertyID inPropertyID,
                                UInt32 inSpecifierSize,
                                const void *inSpecifier,
                                UInt32 *ioPropertyDataSize,
                                void *outPropertyData);

OSStatus AudioFileOpenURL(const char *inFileRef,
                          int8_t inPermissions,
                          UInt32 inFileTypeHint,
                          AudioFileID *outAudioFile);
OSStatus AudioFileOpenWithCallbacks(void *inClientData,
                                    AudioFile_ReadProc inReadFunc,
                                    void *inWriteFunc,
                                    AudioFile_GetSizeProc inGetSizeFunc,
                                    void *inSetSizeFunc,
                                    UInt32 inFileTypeHint,
                                    AudioFileID *outAudioFile);
OSStatus AudioFileGetPropertyInfo(AudioFileID inAudioFile,
                                  AudioFilePropertyID inPropertyID,
                                  UInt32 *outDataSize,
                                  UInt32 *isWritable);
OSStatus AudioFileGetProperty(AudioFileID inAudioFile,
                              AudioFilePropertyID inPropertyID,
                              UInt32 *ioDataSize,
                              void *outPropertyData);
OSStatus AudioFileReadBytes(AudioFileID inAudioFile,
                            Boolean inUseCache,
                            SInt64 inStartingByte,
                            UInt32 *ioNumBytes,
                            void *outBuffer);
OSStatus AudioFileClose(AudioFileID inAudioFile);

OSStatus ExtAudioFileWrapAudioFileID(AudioFileID inFileID,
                                     Boolean inForWriting,
                                     ExtAudioFileRef *outExtAudioFile);
OSStatus ExtAudioFileOpenURL(const char *inURL, ExtAudioFileRef *outExtAudioFile);
OSStatus ExtAudioFileGetProperty(ExtAudioFileRef inExtAudioFile,
                                 ExtAudioFilePropertyID inPropertyID,
                                 UInt32 *ioPropertyDataSize,
                                 void *outPropertyData);
OSStatus ExtAudioFileSetProperty(ExtAudioFileRef inExtAudioFile,
                                 ExtAudioFilePropertyID inPropertyID,
                                 UInt32 inPropertyDataSize,
                                 const void *inPropertyData);
OSStatus ExtAudioFileRead(ExtAudioFileRef inExtAudioFile,
                          UInt32 *ioNumberFrames,
                          AudioBufferList *ioData);
OSStatus ExtAudioFileSeek(ExtAudioFileRef inExtAudioFile, SInt64 inFrameOffset);
OSStatus ExtAudioFileTell(ExtAudioFileRef inExtAudioFile, SInt64 *outFrameOffset);
OSStatus ExtAudioFileDispose(ExtAudioFileRef inExtAudioFile);

ExtendedAudioBufferList *ExtendedAudioBufferList_Create(UInt32 numBuffers,
                                                        UInt32 channelsPerBuffer,
                                                        UInt32 bytesPerBuffer);
OSStatus ExtendedAudioBufferList_Prepare(ExtendedAudioBufferList *eabl,
                                         UInt32 bytesPerBuffer,
                                         Boolean zeroFill);
AudioBufferList *ExtendedAudioBufferList_GetBufferList(ExtendedAudioBufferList *eabl);
void ExtendedAudioBufferList_Destroy(ExtendedAudioBufferList *eabl);

uint64_t CACentralStateDumpRegisterSubsystem(const char *subsystemName, void *dumpCallback);
void CACentralStateDumpUnregisterSubsystem(uint64_t token);

#ifdef __cplusplus
}
#endif

#endif /* AUDIOTOOLBOX_ADDITIONS_H */
