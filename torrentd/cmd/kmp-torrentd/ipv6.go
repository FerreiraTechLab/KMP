package main

import (
	"errors"
	"net"
	"strings"
	"syscall"
)

// ipv6Available reports whether this kernel can open IPv6 sockets. Firmwares built without
// IPv6 refuse them with EAFNOSUPPORT, and anacrolix/torrent then fails to start the client
// ("listen tcp6 ...: address family not supported by protocol") instead of using IPv4 alone.
func ipv6Available() bool {
	for _, network := range []string{"tcp6", "udp6"} {
		var closer interface{ Close() error }
		var err error
		if network == "tcp6" {
			closer, err = net.Listen(network, "[::]:0")
		} else {
			closer, err = net.ListenPacket(network, "[::]:0")
		}
		if err != nil {
			return !isAddressFamilyError(err)
		}
		closer.Close()
	}
	return true
}

func isAddressFamilyError(err error) bool {
	return errors.Is(err, syscall.EAFNOSUPPORT) || errors.Is(err, syscall.EPROTONOSUPPORT) ||
		strings.Contains(err.Error(), "address family not supported")
}
