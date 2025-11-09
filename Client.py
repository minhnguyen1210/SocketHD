from tkinter import *
import tkinter.messagebox as tkMessageBox
from PIL import Image, ImageTk
import socket, threading, os
from RtpPacket import RtpPacket
import time 
from NetworkAnalyzer import NetworkAnalyzer
from AdaptiveController import AdaptiveController

CACHE_FILE_NAME = "cache-"
CACHE_FILE_EXT = ".jpg"

class Client:
    INIT = 0
    READY = 1
    PLAYING = 2
    state = INIT
    
    SETUP = 0
    PLAY = 1
    PAUSE = 2
    TEARDOWN = 3
    
    def __init__(self, master, serveraddr, serverport, rtpport, filename):
        self.master = master
        self.master.protocol("WM_DELETE_WINDOW", self.handler)
        self.createWidgets()
        
        self.serverAddr = serveraddr
        self.serverPort = int(serverport)
        self.rtpPort = int(rtpport)
        self.fileName = filename
        self.rtspSeq = 0
        self.sessionId = 0
        self.requestSent = -1
        self.teardownAcked = 0
        self.frameNbr = 0
        
        # Fragment reassembly
        self.current_frame_data = b''
        self.last_timestamp = -1
        
        # Advanced features
        self.network_analyzer = NetworkAnalyzer()
        self.adaptive_controller = AdaptiveController(initial_quality='HIGH')
        
        # Performance tracking
        self.frame_receive_start = None
        self.frame_assembly_times = []
        
        self.connectToServer()
    
    def createWidgets(self):
        """Build enhanced GUI với statistics panel"""
        self.master.rowconfigure(0, weight=1)  # Video row expands
        self.master.rowconfigure(1, weight=0)  # Button row fixed
        for i in range(4):
            self.master.columnconfigure(i, weight=1)

        # Control buttons
        self.setup = Button(self.master)
        self.setup["text"] = "Setup"
        self.setup["command"] = self.setupMovie
        self.setup.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        
        self.start = Button(self.master)
        self.start["text"] = "Play"
        self.start["command"] = self.playMovie
        self.start.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        
        self.pause = Button(self.master)
        self.pause["text"] = "Pause"
        self.pause["command"] = self.pauseMovie
        self.pause.grid(row=1, column=2, sticky="ew", padx=2, pady=2)
        
        self.teardown = Button(self.master)
        self.teardown["text"] = "Teardown"
        self.teardown["command"] = self.exitClient
        self.teardown.grid(row=1, column=3, sticky="ew", padx=2, pady=2)
        
        # Video display
        self.label = Label(self.master, bg="black") 
        self.label.grid(row=0, column=0, columnspan=4, sticky="nsew", padx=5, pady=5)
        
        # Network stats panel
        self.stats_frame = LabelFrame(self.master, text="📊 Network Statistics", padx=10, pady=5)
        self.stats_frame.grid(row=2, column=0, columnspan=4, sticky=W+E, padx=5, pady=5)
    

        # Stats labels
        self.stats_labels = {}
        stats_items = [
            ('bandwidth', 'Bandwidth:'),
            ('fps', 'Frame Rate:'),
            ('quality', 'Quality:'),
            ('loss', 'Packet Loss:'),
            ('jitter', 'Jitter:'),
            ('frames', 'Frames:')
        ]
        
        for i, (key, text) in enumerate(stats_items):
            row = i // 2
            col = (i % 2) * 2
            
            Label(self.stats_frame, text=text, anchor=W, width=12).grid(
                row=row, column=col, sticky=W, padx=5, pady=2
            )
            self.stats_labels[key] = Label(
                self.stats_frame, text="--", anchor=W, width=20, fg="blue"
            )
            self.stats_labels[key].grid(row=row, column=col+1, sticky=W, padx=5, pady=2)
        
        # Status bar
        self.status_bar = Label(
            self.master, text="Sẵn sàng", anchor=W, bg="lightgray", relief=SUNKEN
        )
        self.status_bar.grid(row=3, column=0, columnspan=4, sticky=W+E, padx=5, pady=2)
    
    def setupMovie(self):
        if self.state == self.INIT:
            self.sendRtspRequest(self.SETUP)
    
    def playMovie(self):
        if self.state == self.READY:
            threading.Thread(target=self.listenRtp, daemon=True).start()
            threading.Thread(target=self.updateStatsDisplay, daemon=True).start()
            self.playEvent = threading.Event()
            self.playEvent.clear()
            self.sendRtspRequest(self.PLAY)
    
    def pauseMovie(self):
        if self.state == self.PLAYING:
            self.sendRtspRequest(self.PAUSE)
    
    def exitClient(self):
        """Exit with statistics report"""
        # Print final statistics
        stats = self.network_analyzer.get_stats()
        print("\n" + "="*60)
        print("📊 FINAL STATISTICS REPORT")
        print("="*60)
        print(f"Total Runtime:     {stats['runtime_sec']} seconds")
        print(f"Total Data:        {stats['total_mb']} MB")
        print(f"Average Bandwidth: {stats['bandwidth_mbps']} Mbps")
        print(f"Average FPS:       {stats['frame_rate']} fps")
        print(f"Packet Loss:       {stats['loss_rate']}%")
        print(f"Late Packets:      {stats['late_packets']}")
        print(f"Duplicate Packets: {stats['duplicate_packets']}")
        print(f"Jitter:            {stats['jitter_ms']} ms")
        print("="*60)
        
        self.sendRtspRequest(self.TEARDOWN)
        self.master.destroy()
        os.remove(CACHE_FILE_NAME + str(self.sessionId) + CACHE_FILE_EXT)
    
    def listenRtp(self):
        """Enhanced RTP listener với network analysis"""
        while True:
            try:
                data = self.rtpSocket.recv(20480)
                if data:
                    rtpPacket = RtpPacket()
                    rtpPacket.decode(data)
                    
                    curr_timestamp = rtpPacket.timestamp()
                    marker = rtpPacket.marker()
                    payload = rtpPacket.getPayload()
                    seq_num = rtpPacket.seqNum()
                    
                    # Record packet for analysis
                    self.network_analyzer.record_packet(seq_num, len(data), curr_timestamp)
                    
                    # Start timing frame assembly
                    if len(self.current_frame_data) == 0:
                        self.frame_receive_start = time.time()
                    
                    # Handle packet loss detection
                    if self.last_timestamp != -1 and curr_timestamp != self.last_timestamp:
                        if len(self.current_frame_data) > 0:
                            self.updateStatus(f"⚠ Frame incomplete, discarding...")
                        self.current_frame_data = b''
                    
                    # Accumulate fragments
                    self.current_frame_data += payload
                    
                    # Complete frame received
                    if marker == 1:
                        self.frameNbr += 1
                        
                        # Record frame completion time
                        if self.frame_receive_start:
                            assembly_time = time.time() - self.frame_receive_start
                            self.frame_assembly_times.append(assembly_time)
                        
                        # Display frame
                        try:
                            cache_file = self.writeFrame(self.current_frame_data)
                            self.updateMovie(cache_file)
                            self.network_analyzer.record_frame()
                            
                            # Check adaptive quality adjustment
                            stats = self.network_analyzer.get_stats()
                            adjustment = self.adaptive_controller.should_adjust(stats)
                            if adjustment:
                                self.adaptive_controller.adjust_quality(adjustment)
                                self.sendQualityUpdate()
                        
                        except Exception as e:
                            print(f"✗ Display error: {e}")
                        
                        self.current_frame_data = b''
                        self.frame_receive_start = None
                    
                    self.last_timestamp = curr_timestamp
            
            except socket.timeout:
                continue
            except Exception as e:
                if self.playEvent.isSet():
                    break
                if self.teardownAcked == 1:
                    try:
                        self.rtpSocket.shutdown(socket.SHUT_RDWR)
                        self.rtpSocket.close()
                    except:
                        pass
                    break
    
    def updateStatsDisplay(self):
        """Update statistics display every second"""
        while True:
            try:
                time.sleep(1)
                if self.state != self.PLAYING:
                    continue
                
                stats = self.network_analyzer.get_stats()
                quality = self.adaptive_controller.get_quality()
                
                # Update labels
                self.stats_labels['bandwidth'].config(
                    text=f"{stats['bandwidth_mbps']} Mbps"
                )
                self.stats_labels['fps'].config(
                    text=f"{stats['frame_rate']} fps"
                )
                self.stats_labels['quality'].config(
                    text=f"{quality} ({self.adaptive_controller.get_mtu()})"
                )
                self.stats_labels['loss'].config(
                    text=f"{stats['loss_rate']}% ({stats['lost_packets']} packets)"
                )
                self.stats_labels['jitter'].config(
                    text=f"{stats['jitter_ms']} ms"
                )
                self.stats_labels['frames'].config(
                    text=f"{self.frameNbr} ({stats['total_mb']} MB)"
                )
                
            except Exception as e:
                break
    
    def sendQualityUpdate(self):
        """Gửi thông tin quality update cho server (tùy chọn)"""
        # Có thể implement RTSP DESCRIBE hoặc custom message
        pass
    
    def updateStatus(self, message):
        """Update status bar"""
        try:
            self.status_bar.config(text=message)
        except:
            pass
    
    def writeFrame(self, data):
        cachename = CACHE_FILE_NAME + str(self.sessionId) + CACHE_FILE_EXT
        with open(cachename, "wb") as file:
            file.write(data)
        return cachename
    
    def updateMovie(self, imageFile):
        try:
            photo = ImageTk.PhotoImage(Image.open(imageFile))
            self.label.configure(image=photo)
            self.label.image = photo
        except Exception as e:
            print(f"Update error: {e}")
    
    def connectToServer(self):
        self.rtspSocket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.rtspSocket.connect((self.serverAddr, self.serverPort))
            self.updateStatus(f"Connected to {self.serverAddr}:{self.serverPort}")
        except Exception as e:
            tkMessageBox.showwarning('Connection Failed', f'Failed: {e}')
    
    def sendRtspRequest(self, requestCode):
        request = ""
        
        if requestCode == self.SETUP and self.state == self.INIT:
            threading.Thread(target=self.recvRtspReply, daemon=True).start()
            self.rtspSeq += 1
            request = f"SETUP {self.fileName} RTSP/1.0\nCSeq: {self.rtspSeq}\nTransport: RTP/UDP; client_port={self.rtpPort}"
            self.requestSent = self.SETUP
        
        elif requestCode == self.PLAY and self.state == self.READY:
            self.rtspSeq += 1
            request = f"PLAY {self.fileName} RTSP/1.0\nCSeq: {self.rtspSeq}\nSession: {self.sessionId}"
            self.requestSent = self.PLAY
        
        elif requestCode == self.PAUSE and self.state == self.PLAYING:
            self.rtspSeq += 1
            request = f"PAUSE {self.fileName} RTSP/1.0\nCSeq: {self.rtspSeq}\nSession: {self.sessionId}"
            self.requestSent = self.PAUSE
        
        elif requestCode == self.TEARDOWN and not self.state == self.INIT:
            self.rtspSeq += 1
            request = f"TEARDOWN {self.fileName} RTSP/1.0\nCSeq: {self.rtspSeq}\nSession: {self.sessionId}"
            self.requestSent = self.TEARDOWN
        else:
            return
        
        try:
            self.rtspSocket.send(request.encode("utf-8"))
        except Exception as e:
            print(f"Send error: {e}")
    
    def recvRtspReply(self):
        while True:
            try:
                reply = self.rtspSocket.recv(1024)
                if reply:
                    self.parseRtspReply(reply.decode("utf-8"))
                if self.requestSent == self.TEARDOWN:
                    self.rtspSocket.shutdown(socket.SHUT_RDWR)
                    self.rtspSocket.close()
                    break
            except:
                break
    
    def parseRtspReply(self, data):
        try:
            lines = data.split('\n')
            seqNum = int(lines[1].split(' ')[1])
            
            if seqNum == self.rtspSeq:
                session = int(lines[2].split(' ')[1])
                
                if self.sessionId == 0:
                    self.sessionId = session
                
                if self.sessionId == session:
                    if int(lines[0].split(' ')[1]) == 200:
                        if self.requestSent == self.SETUP:
                            self.state = self.READY
                            self.openRtpPort()
                            self.updateStatus("✓ Ready to play")
                        elif self.requestSent == self.PLAY:
                            self.state = self.PLAYING
                            self.updateStatus("▶ Playing...")
                        elif self.requestSent == self.PAUSE:
                            self.state = self.READY
                            self.playEvent.set()
                            self.updateStatus("⏸ Paused")
                        elif self.requestSent == self.TEARDOWN:
                            self.state = self.INIT
                            self.teardownAcked = 1
                            self.updateStatus("Stopped")
        except Exception as e:
            print(f"Parse error: {e}")
    
    def openRtpPort(self):
        try:
            self.rtpSocket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.rtpSocket.settimeout(0.5)
            self.rtpSocket.bind(('', self.rtpPort))
        except Exception as e:
            tkMessageBox.showwarning('Unable to Bind', 'Unable to bind PORT=%d' %self.rtpPort)
    
    def handler(self):
        self.pauseMovie()
        if tkMessageBox.askokcancel("Quit?", "Are you sure you want to quit?"):
            self.exitClient()
        else:
            self.playMovie()