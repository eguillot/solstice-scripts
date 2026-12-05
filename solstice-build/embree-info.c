/* Print the Embree build and the kernels selected on this CPU: the "Targets"
 * lines list the ISAs compiled into libembree4 and those the CPU supports.
 * Built in the solstice-noble-avx2 image as /usr/local/bin/embree-info. */
#include <embree4/rtcore.h>
#include <stdio.h>

int
main(void)
{
  RTCDevice dev = rtcNewDevice("verbose=1");
  if(!dev) {
    fprintf(stderr, "embree-info: rtcNewDevice failed (error %d)\n",
      (int)rtcGetDeviceError(NULL));
    return 1;
  }
  printf("RTC_DEVICE_PROPERTY_VERSION: %ld\n",
    (long)rtcGetDeviceProperty(dev, RTC_DEVICE_PROPERTY_VERSION));
  rtcReleaseDevice(dev);
  return 0;
}
