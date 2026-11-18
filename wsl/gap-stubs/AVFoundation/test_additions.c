#define _POSIX_C_SOURCE 200809L
#include "AVFoundation_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void test_aspect_ratio_geometry(void) {
    CGSize aspect16x9 = { 1920.0, 1080.0 };
    CGRect box = { { 10.0, 20.0 }, { 800.0, 600.0 } };
    CGRect fit = AVMakeRectWithAspectRatioInsideRect(aspect16x9, box);
    assert(fabs(fit.size.width - 800.0) < 1e-6);
    assert(fabs(fit.size.height - 450.0) < 1e-6);
    assert(fabs(fit.origin.x - 10.0) < 1e-6);
    assert(fabs(fit.origin.y - 95.0) < 1e-6);

    CGSize invalid = { 0.0, 100.0 };
    CGRect empty = AVMakeRectWithAspectRatioInsideRect(invalid, box);
    assert(empty.size.width == 0.0 && empty.size.height == 0.0);
    printf("  [PASS] AVMakeRectWithAspectRatioInsideRect geometry math\n");
}

static void test_asset_tracks_metadata_and_isobmff_probe(void) {
    /* 1. Synthetic URL asset introspection */
    AVURL *url = [AVURL fileURLWithPath:"/System/Documentation/DemoCapture.mov"];
    AVURLAsset *asset = [AVURLAsset URLAssetWithURL:url options:nil];
    assert(asset != nil);
    assert([asset isPlayable] == YES && [asset isReadable] == YES && [asset hasProtectedContent] == NO);
    assert(fabs(AVCMTimeGetSeconds([asset duration]) - 10.0) < 1e-6);
    assert([asset statusOfValueForKey:[AVString stringWithUTF8String:"tracks"] error:NULL] == AVKeyValueStatusLoaded);

    AVArray *tracks = [asset tracks];
    assert([tracks count] == 2);
    AVArray *vtracks = [asset tracksWithMediaType:AVMediaTypeVideo];
    AVArray *atracks = [asset tracksWithMediaType:AVMediaTypeAudio];
    assert([vtracks count] == 1 && [atracks count] == 1);

    AVAssetTrack *vt = (AVAssetTrack *)[vtracks firstObject];
    assert([vt trackID] == 1);
    assert([vt naturalSize].width == 1920.0 && [vt naturalSize].height == 1080.0);
    assert(fabsf([vt nominalFrameRate] - 60.0f) < 1e-3f);
    assert([vt hasMediaCharacteristic:AVMediaCharacteristicVisual] == YES);
    assert([vt hasMediaCharacteristic:AVMediaCharacteristicContainsAlphaChannel] == NO);

    AVArray *meta = [asset commonMetadata];
    assert([meta count] == 1);
    AVMetadataItem *title = (AVMetadataItem *)[meta firstObject];
    assert(strcmp([[title stringValue] UTF8String], "DemoCapture.mov") == 0);

    /* 2. Real ISO-BMFF (.mp4) export + duration probe */
    char tmp_mp4[] = "/tmp/avf-test-XXXXXX";
    int fd = mkstemp(tmp_mp4);
    assert(fd >= 0);
    close(fd);

    AVAssetExportSession *exp = [AVAssetExportSession exportSessionWithAsset:asset
                                                                  presetName:AVAssetExportPresetHighestQuality];
    [exp setOutputURL:[AVURL fileURLWithPath:tmp_mp4]];
    [exp setOutputFileType:AVFileTypeMPEG4];
    [exp exportSynchronously];
    assert([exp status] == AVAssetExportSessionStatusCompleted);
    assert(fabsf([exp progress] - 1.0f) < 1e-5f);

    AVURLAsset *probed = [AVURLAsset URLAssetWithURL:[AVURL fileURLWithPath:tmp_mp4] options:nil];
    assert(fabs(AVCMTimeGetSeconds([probed duration]) - 10.0) < 1e-6);
    unlink(tmp_mp4);

    /* 3. Thumbnail image generation */
    AVAssetImageGenerator *gen = [AVAssetImageGenerator assetImageGeneratorWithAsset:asset];
    CGSize maxSz = { 320.0, 320.0 };
    [gen setMaximumSize:maxSz];
    [gen setAppliesPreferredTrackTransform:YES];
    CMTime actual = AVCMTimeMake(0, 0);
    CGImageRef img = [gen copyCGImageAtTime:AVCMTimeMake(1500, 600) actualTime:&actual error:NULL];
    assert(img != NULL);
    assert(AVCGImageGetWidth(img) == 320 && AVCGImageGetHeight(img) == 180);
    assert(fabs(AVCMTimeGetSeconds(actual) - 2.5) < 1e-6);
    AVCGImageRelease(img);
    printf("  [PASS] AVURLAsset, AVAssetTrack, AVMetadataItem, ISO-BMFF probe & AVAssetImageGenerator\n");
}

static void test_player_composition_writer_and_capture(void) {
    /* Player + QueuePlayer + PlayerLayer */
    AVPlayerItem *it1 = [AVPlayerItem playerItemWithURL:[AVURL fileURLWithPath:"/tmp/clip1.mp4"]];
    AVPlayerItem *it2 = [AVPlayerItem playerItemWithURL:[AVURL fileURLWithPath:"/tmp/clip2.mp4"]];
    id items[2] = { it1, it2 };
    AVQueuePlayer *qp = [AVQueuePlayer queuePlayerWithItems:[AVArray arrayWithObjects:items count:2]];
    assert([qp status] == AVPlayerStatusReadyToPlay);
    assert([qp currentItem] == it1);
    [qp play];
    assert([qp rate] == 1.0f && [qp timeControlStatus] == AVPlayerTimeControlStatusPlaying);
    [qp seekToTime:AVCMTimeMake(2400, 600)];
    assert(fabs(AVCMTimeGetSeconds([qp currentTime]) - 4.0) < 1e-6);
    [qp advanceToNextItem];
    assert([qp currentItem] == it2);
    [qp pause];
    assert([qp rate] == 0.0f);

    AVPlayerLayer *layer = [AVPlayerLayer playerLayerWithPlayer:qp];
    CGRect lbounds = { { 0.0, 0.0 }, { 400.0, 400.0 } };
    [layer setBounds:lbounds];
    CGRect vrect = [layer videoRect];
    assert(fabs(vrect.size.width - 400.0) < 1e-6 && fabs(vrect.size.height - 225.0) < 1e-6);

    /* Composition + VideoComposition */
    AVMutableComposition *comp = [AVMutableComposition composition];
    assert([comp insertTimeRange:AVCMTimeRangeMake(AVCMTimeMake(0, 600), AVCMTimeMake(1800, 600))
                         ofAsset:[it1 asset]
                          atTime:AVCMTimeMake(0, 600)
                           error:NULL] == YES);
    assert(fabs(AVCMTimeGetSeconds([comp duration]) - 3.0) < 1e-6);
    AVMutableVideoComposition *vc = [AVMutableVideoComposition videoCompositionWithPropertiesOfAsset:comp];
    assert([vc renderSize].width == 1920.0 && [vc renderSize].height == 1080.0);

    /* AssetWriter + PixelBufferAdaptor + MetadataAdaptor */
    char tmp_mov[] = "/tmp/avf-writer-XXXXXX";
    int fd = mkstemp(tmp_mov);
    assert(fd >= 0);
    close(fd);
    AVAssetWriter *writer = [AVAssetWriter assetWriterWithURL:[AVURL fileURLWithPath:tmp_mov]
                                                     fileType:AVFileTypeQuickTimeMovie
                                                        error:NULL];
    AVAssetWriterInput *vin = [AVAssetWriterInput assetWriterInputWithMediaType:AVMediaTypeVideo outputSettings:nil];
    AVAssetWriterInput *min = [AVAssetWriterInput assetWriterInputWithMediaType:AVMediaTypeMetadata outputSettings:nil];
    AVAssetWriterInputPixelBufferAdaptor *pba =
        [AVAssetWriterInputPixelBufferAdaptor assetWriterInputPixelBufferAdaptorWithAssetWriterInput:vin
                                                                         sourcePixelBufferAttributes:nil];
    AVAssetWriterInputMetadataAdaptor *mda =
        [AVAssetWriterInputMetadataAdaptor assetWriterInputMetadataAdaptorWithAssetWriterInput:min];
    assert([writer canAddInput:vin] && [writer canAddInput:min]);
    [writer addInput:vin];
    [writer addInput:min];
    assert([writer startWriting] == YES && [writer status] == AVAssetWriterStatusWriting);
    [writer startSessionAtSourceTime:AVCMTimeMake(0, 600)];
    assert([pba appendPixelBuffer:(CVPixelBufferRef)0x1 withPresentationTime:AVCMTimeMake(0, 600)] == YES);
    assert([pba appendedFrameCount] == 1);
    AVTimedMetadataGroup *grp = [[[AVTimedMetadataGroup alloc] initWithItems:[AVArray array]
                                                                   timeRange:AVCMTimeRangeMake(AVCMTimeMake(0, 600), AVCMTimeMake(60, 600))] autorelease];
    assert([mda appendTimedMetadataGroup:grp] == YES && [mda appendedGroupCount] == 1);
    [vin markAsFinished];
    [min markAsFinished];
    assert([writer finishWriting] == YES && [writer status] == AVAssetWriterStatusCompleted);
    unlink(tmp_mov);

    /* Headless CaptureSession + DiscoverySession */
    AVCaptureDeviceDiscoverySession *disc =
        [AVCaptureDeviceDiscoverySession discoverySessionWithDeviceTypes:nil
                                                               mediaType:AVMediaTypeVideo
                                                                position:AVCaptureDevicePositionUnspecified];
    assert([[disc devices] count] == 0);
    assert([AVCaptureDevice defaultDeviceWithMediaType:AVMediaTypeVideo] == nil);
    AVCaptureSession *sess = [[[AVCaptureSession alloc] init] autorelease];
    AVCaptureVideoDataOutput *vout = [[[AVCaptureVideoDataOutput alloc] init] autorelease];
    assert([sess canAddOutput:vout]);
    [sess addOutput:vout];
    [sess startRunning];
    assert([sess isRunning] == YES);
    [sess stopRunning];
    assert([sess isRunning] == NO);
    printf("  [PASS] AVQueuePlayer, AVPlayerLayer, AVMutableComposition, AVAssetWriter & AVCaptureSession\n");
}

static void test_all_76_xcode_symbols_present(void) {
    static const char *const xcode_76_syms[] = {
        "AVMakeRectWithAspectRatioInsideRect",
        /* 45 string constants */
        "AVMediaTypeVideo", "AVMediaTypeAudio", "AVMediaTypeMetadata",
        "AVMediaCharacteristicContainsAlphaChannel",
        "AVFileTypeQuickTimeMovie", "AVFileTypeMPEG4", "AVFileType3GPP", "AVFileTypeAppleM4V",
        "AVVideoCodecKey", "AVVideoWidthKey", "AVVideoHeightKey",
        "AVVideoCodecH264", "AVVideoCodecTypeH264", "AVVideoCodecTypeHEVC", "AVVideoCodecTypeHEVCWithAlpha",
        "AVVideoCompressionPropertiesKey", "AVVideoAverageBitRateKey", "AVVideoMaxKeyFrameIntervalKey",
        "AVVideoProfileLevelKey", "AVVideoProfileLevelH264HighAutoLevel",
        "AVVideoColorPropertiesKey", "AVVideoColorPrimariesKey", "AVVideoColorPrimaries_ITU_R_709_2",
        "AVVideoTransferFunctionKey", "AVVideoTransferFunction_ITU_R_709_2",
        "AVVideoYCbCrMatrixKey", "AVVideoYCbCrMatrix_ITU_R_709_2",
        "AVLayerVideoGravityResizeAspect", "AVLayerVideoGravityResizeAspectFill",
        "AVPlayerItemDidPlayToEndTimeNotification", "AVFoundationErrorDomain",
        "AVURLAssetOverrideFileTypeKey", "AVURLAssetPreferPreciseDurationAndTimingKey",
        "AVCaptureSessionPresetHigh",
        "AVCaptureDeviceTypeBuiltInWideAngleCamera", "AVCaptureDeviceTypeBuiltInDualCamera",
        "AVCaptureDeviceTypeBuiltInLiDARDepthCamera", "AVCaptureDeviceTypeBuiltInTelephotoCamera",
        "AVCaptureDeviceTypeBuiltInTripleCamera", "AVCaptureDeviceTypeBuiltInTrueDepthCamera",
        "AVCaptureDeviceTypeBuiltInUltraWideCamera", "AVCaptureDeviceTypeContinuityCamera",
        "AVCaptureDeviceTypeDeskViewCamera", "AVCaptureDeviceTypeExternal",
        "AVCaptureDeviceTypeExternalUnknown",
        /* 30 Objective-C classes */
        "OBJC_CLASS_$_AVPlayer", "OBJC_CLASS_$_AVAssetImageGenerator",
        "OBJC_CLASS_$_AVPlayerItem", "OBJC_CLASS_$_AVURLAsset",
        "OBJC_CLASS_$_AVAssetTrack", "OBJC_CLASS_$_AVAssetWriter",
        "OBJC_CLASS_$_AVAssetWriterInput", "OBJC_CLASS_$_AVAssetWriterInputPixelBufferAdaptor",
        "OBJC_CLASS_$_AVCaptureDeviceInput", "OBJC_CLASS_$_AVCaptureSession",
        "OBJC_CLASS_$_AVCaptureVideoDataOutput", "OBJC_CLASS_$_AVPlayerItemVideoOutput",
        "OBJC_CLASS_$_AVAsset", "OBJC_CLASS_$_AVCaptureDevice",
        "OBJC_CLASS_$_AVCaptureDeviceDiscoverySession", "OBJC_CLASS_$_AVMutableVideoComposition",
        "OBJC_CLASS_$_AVAssetExportSession", "OBJC_CLASS_$_AVAssetWriterInputMetadataAdaptor",
        "OBJC_CLASS_$_AVCaptureConnection", "OBJC_CLASS_$_AVCaptureInput",
        "OBJC_CLASS_$_AVCaptureOutput", "OBJC_CLASS_$_AVMutableComposition",
        "OBJC_CLASS_$_AVMutableMetadataItem", "OBJC_CLASS_$_AVMutableVideoCompositionInstruction",
        "OBJC_CLASS_$_AVMutableVideoCompositionLayerInstruction", "OBJC_CLASS_$_AVPlayerCaptionLayer",
        "OBJC_CLASS_$_AVPlayerLayer", "OBJC_CLASS_$_AVQueuePlayer",
        "OBJC_CLASS_$_AVTimedMetadataGroup", "OBJC_CLASS_$_AVVideoCompositionLayerInstruction"
    };
    const size_t n_syms = sizeof(xcode_76_syms) / sizeof(xcode_76_syms[0]);
    assert(n_syms == 76);

    void *dl = dlopen("./libAVFoundation_additions.so", RTLD_NOW);
    assert(dl != NULL);
    for (size_t i = 0; i < n_syms; i++) {
        void *addr = dlsym(dl, xcode_76_syms[i]);
        if (!addr) {
            fprintf(stderr, "MISSING SYMBOL: %s\n", xcode_76_syms[i]);
            assert(addr != NULL);
        }
        /* For class symbols and string globals, verify pointer value is initialized non-NULL */
        if (strncmp(xcode_76_syms[i], "OBJC_CLASS_$_", 13) == 0 ||
            strcmp(xcode_76_syms[i], "AVMakeRectWithAspectRatioInsideRect") != 0) {
            void *deref = *(void **)addr;
            assert(deref != NULL);
        }
    }
    dlclose(dl);
    printf("  [PASS] verified 76 / 76 Xcode 27.2 imported AVFoundation symbols resolved & non-NULL\n");
}

int main(void) {
    printf("=== libAVFoundation_additions verification suite ===\n");
    test_aspect_ratio_geometry();
    test_asset_tracks_metadata_and_isobmff_probe();
    test_player_composition_writer_and_capture();
    test_all_76_xcode_symbols_present();
    printf("ALL AVFoundation TESTS PASSED.\n");
    return 0;
}
