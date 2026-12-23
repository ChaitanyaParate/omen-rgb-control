obj-m += hp-wmi-rgb.o

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD := $(shell pwd)

LLVM_DETECTED := $(shell grep -iq clang /proc/version && echo 1 || echo 0)
LLVM ?= $(LLVM_DETECTED)

all:
ifeq ($(LLVM),1)
	$(MAKE) LLVM=1 -C $(KDIR) M=$(PWD) modules
else
	$(MAKE) -C $(KDIR) M=$(PWD) modules
endif

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean

.PHONY: all clean
